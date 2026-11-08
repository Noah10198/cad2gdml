"""
CADReader - Multi-format CAD geometry file reader.

Supports STEP (.step/.stp), IGES (.igs/.iges), BREP (.brep), and STL (.stl).
All formats are converted to TopoDS_Shape and organized into the same
GDataNode tree structure for downstream processing.
"""

from typing import List, Optional, Callable
from pathlib import Path

from OCC.Core.STEPControl import STEPControl_Reader
from OCC.Core.IGESControl import IGESControl_Reader
from OCC.Core.StlAPI import StlAPI_Reader
from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepTools import breptools
from OCC.Core.TopoDS import TopoDS_Shape, TopoDS_Iterator
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.TopAbs import TopAbs_SOLID, TopAbs_SHELL, TopAbs_COMPOUND, TopAbs_FACE, TopAbs_EDGE
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.TDF import TDF_Label, TDF_LabelSequence

# XDE (extended data exchange) is what carries the STEP product names and the
# assembly structure -- STEPControl_Reader drops both.  Kept optional so the
# module still imports on builds without STEPCAFControl.
try:
    from OCC.Core.STEPCAFControl import STEPCAFControl_Reader
    from OCC.Core.TDocStd import TDocStd_Document
    from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool
    _HAS_XDE = True
except ImportError:  # pragma: no cover - depends on the pythonocc build
    _HAS_XDE = False

from .g_data_node import GDataNode, NodeType


class CADReader:
    """
    Multi-format CAD file reader.

    Supports STEP, IGES, BREP, and STL formats. Dispatches to the correct
    OCC reader based on file extension and returns a uniform GDataNode tree.
    """

    # Supported extensions mapped to human-readable names
    FORMATS = {
        ".step": "STEP",
        ".stp": "STEP",
        ".igs": "IGES",
        ".iges": "IGES",
        ".brep": "BREP",
        ".stl": "STL",
    }

    def __init__(self):
        self._file_paths: List[str] = []
        # Per-file name counter, reset at the start of every import: keeps the
        # names unique inside one file, which GDML <volume name> requires.
        self._used_names: set = set()

    def set_file_list(self, file_paths: List[str]):
        """Set the list of files to read."""
        self._file_paths = file_paths

    def read_file(self, file_path: str, error_info: List[str],
                  progress_callback=None) -> Optional[GDataNode]:
        """
        Read a single CAD file. Format is auto-detected from the extension.

        Args:
            file_path: Path to the CAD file.
            error_info: List to append error messages to.
            progress_callback: Optional callable(current_step, total_steps)
                               called after each root/shape transfer.

        Returns:
            File node (with all child geometry nodes), or None on failure.
        """
        ext = Path(file_path).suffix.lower()
        fmt = self.FORMATS.get(ext)
        if fmt is None:
            error_info.append(f"Unsupported format: {file_path}")
            return None

        try:
            if fmt == "STEP":
                return self._read_step(file_path, error_info, progress_callback)
            elif fmt == "IGES":
                return self._read_iges(file_path, error_info, progress_callback)
            elif fmt == "BREP":
                return self._read_brep(file_path, error_info, progress_callback)
            elif fmt == "STL":
                return self._read_stl(file_path, error_info, progress_callback)
        except Exception as e:
            error_info.append(f"Error reading {file_path}: {str(e)}")
            return None

        return None

    # ── Format-specific readers ────────────────────────────────────────

    def _read_step(self, file_path: str, error_info: List[str],
                   progress_callback=None) -> Optional[GDataNode]:
        """Read a STEP file, preferring the XDE reader (names + structure).

        STEPControl_Reader only transfers geometry: the product names that a
        CAD program shows in its tree live in the PRODUCT /
        NEXT_ASSEMBLY_USAGE_OCCURRENCE entities and are reachable only through
        the XDE layer (STEPCAFControl_Reader + XCAFDoc).  We therefore try XDE
        first and fall back to the plain geometric reader when XDE is not
        available or fails, so behaviour never gets worse than before.
        """
        if _HAS_XDE:
            node = self._read_step_xde(file_path, error_info, progress_callback)
            if node is not None:
                return node
        return self._read_step_legacy(file_path, error_info, progress_callback)

    def _read_step_xde(self, file_path: str, error_info: List[str],
                       progress_callback=None) -> Optional[GDataNode]:
        """Read a STEP file through XDE and name the nodes after the product.

        Returns None (without appending an error) when XDE cannot handle the
        file, so that the caller can fall back to _read_step_legacy.
        """
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        if reader.ReadFile(file_path) != IFSelect_RetDone:
            return None

        doc = TDocStd_Document("pythonocc-doc-step-import")
        if not reader.Transfer(doc):
            return None

        shape_tool = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
        roots = TDF_LabelSequence()
        shape_tool.GetFreeShapes(roots)
        if roots.Length() == 0:
            return None

        file_name = Path(file_path).stem
        file_node = GDataNode(NodeType.STEP_FILE, file_name)
        self._used_names = set()

        for i in range(1, roots.Length() + 1):
            # A root assembly gets no node of its own (same shape of tree as
            # before), its components are attached to the file node directly.
            self._add_label_to_node(roots.Value(i), shape_tool, file_node,
                                    file_name, i, depth=0,
                                    parent_accum=None, create_node=False)

        if not file_node.children:
            return None

        if progress_callback is not None:
            progress_callback(1, 1, file_node.get_leaf_nodes())

        return file_node

    # ── XDE helpers ────────────────────────────────────────────────────

    @staticmethod
    def _label_name(label) -> str:
        """Read the product name stored on an XDE label.

        pythonocc exposes it as TDF_Label.GetLabelName(); TDataStd_Name.Get is
        not bound in every build, hence the getattr guard.  Returns "" when the
        label carries no name, which is common for STEP files exported from
        some systems.
        """
        getter = getattr(label, "GetLabelName", None)
        if getter is None:
            return ""
        try:
            return (getter() or "").strip()
        except Exception:
            return ""

    def _unique_name(self, base: str, parent_hint: str = "") -> str:
        """Return a name that is unique within the file being imported.

        GDML requires unique <volume> names and mesh_runner keys its results by
        node name, so duplicates would silently overwrite each other.  On a
        collision the parent's name is tried first, which reads far better than
        a bare numeric suffix when one part is instanced several times.
        """
        base = (base or "").strip() or "Part"
        taken = self._used_names
        if base not in taken:
            taken.add(base)
            return base
        if parent_hint:
            candidate = f"{parent_hint}_{base}"
            if candidate not in taken:
                taken.add(candidate)
                return candidate
        n = 2
        while f"{base}_{n}" in taken:
            n += 1
        candidate = f"{base}_{n}"
        taken.add(candidate)
        return candidate

    def _add_label_to_node(self, label, shape_tool, parent_node: GDataNode,
                           file_name: str, index: int, depth: int,
                           parent_accum: Optional[TopLoc_Location],
                           create_node: bool = True):
        """Add one XDE label (assembly or part) and its children to the tree."""
        shape = shape_tool.GetShape(label)
        if shape.IsNull():
            return

        # The instance transform sits on the shape returned by GetShape(), so
        # composing it with the parent's accumulated location bakes the leaves
        # into world coordinates, exactly as the compound walker does.
        child_accum = shape.Location()
        if parent_accum is not None:
            child_accum = parent_accum.Multiplied(child_accum)
        baked = self._bake_location(shape, child_accum)

        base_name = self._label_name(label) or f"{file_name}_{index}"

        # An instance label only points at a part/assembly definition, it owns
        # no components of its own: resolve the reference first, otherwise a
        # repeated sub-assembly collapses into a single leaf.
        definition = label
        if shape_tool.IsReference(label):
            referred = TDF_Label()
            shape_tool.GetReferredShape(label, referred)
            if not referred.IsNull():
                definition = referred
                if not base_name or base_name == f"{file_name}_{index}":
                    base_name = self._label_name(referred) or base_name

        components = TDF_LabelSequence()
        if shape_tool.IsAssembly(definition):
            shape_tool.GetComponents(definition, components, False)

        parent_hint = "" if parent_node.node_type == NodeType.STEP_FILE else parent_node.name

        if components.Length() > 0:
            if create_node:
                asm_node = GDataNode(NodeType.GEO_NODE,
                                     self._unique_name(base_name))
                asm_node.shape = baked
                parent_node.add_child(asm_node)
            else:
                asm_node = parent_node
            for i in range(1, components.Length() + 1):
                self._add_label_to_node(components.Value(i), shape_tool,
                                        asm_node, file_name, i, depth + 1,
                                        child_accum, create_node=True)
            return

        if baked.ShapeType() == TopAbs_COMPOUND:
            # A part made of several solids: expose them one by one, named
            # after the part, so each can be meshed and scored separately.
            it = TopoDS_Iterator(baked)
            child_index = 0
            added = 0
            while it.More():
                child_index += 1
                child_shape = it.Value()
                child_type = child_shape.ShapeType()
                if child_type in (TopAbs_SOLID, TopAbs_SHELL):
                    type_name = "Solid" if child_type == TopAbs_SOLID else "Shell"
                    node = GDataNode(NodeType.GEO_NODE, self._unique_name(
                        f"{base_name}_{type_name}_{child_index}", parent_hint))
                    node.shape = child_shape
                    parent_node.add_child(node)
                    added += 1
                it.Next()
            if added == 0:
                node = GDataNode(NodeType.GEO_NODE,
                                 self._unique_name(base_name, parent_hint))
                node.shape = baked
                parent_node.add_child(node)
            return

        leaf = GDataNode(NodeType.GEO_NODE,
                         self._unique_name(base_name, parent_hint))
        leaf.shape = baked
        parent_node.add_child(leaf)

    def _read_step_legacy(self, file_path: str, error_info: List[str],
                          progress_callback=None) -> Optional[GDataNode]:
        """Read a STEP (.step/.stp) file using STEPControl_Reader.

        Uses TransferRoots() (bulk transfer) for maximum speed — this is much
        faster than per-root TransferRoot(i) + per-leaf AIS_Shape creation
        inside the callback.  After building the tree, the final callback
        reports the total leaf count to the caller.
        """
        reader = STEPControl_Reader()
        if reader.ReadFile(file_path) != 1:  # IFSelect_RetDone
            error_info.append(f"Failed to read STEP file: {file_path}")
            return None

        total_roots = reader.NbRootsForTransfer()
        if total_roots == 0:
            error_info.append(f"No transferable roots in STEP file: {file_path}")
            return None

        file_name = Path(file_path).stem
        file_node = GDataNode(NodeType.STEP_FILE, file_name)

        # Bulk transfer — one fast call, much cheaper than per-root loops
        reader.TransferRoots()
        nb_shapes = reader.NbShapes()
        for i in range(1, nb_shapes + 1):
            shape = reader.Shape(i)
            if shape.IsNull():
                continue
            self._add_shape_to_node(shape, file_node, file_name, i)
            # Keep the caller's progress box alive while the tree is built:
            # this loop is where most of the wall-clock time goes on big files.
            if progress_callback is not None:
                progress_callback(i, nb_shapes)

        # Report progress once with all leaf nodes for rendering
        if progress_callback is not None:
            leaves = file_node.get_leaf_nodes()
            progress_callback(1, 1, leaves)

        return file_node

    def _read_iges(self, file_path: str, error_info: List[str],
                   progress_callback=None) -> Optional[GDataNode]:
        """Read an IGES (.igs/.iges) file."""
        reader = IGESControl_Reader()
        if reader.ReadFile(file_path) != 1:  # IFSelect_RetDone
            error_info.append(f"Failed to read IGES file: {file_path}")
            return None
        reader.TransferRoots()
        file_node = self._build_multi_shape_node(file_path, reader.NbShapes(),
                                                 lambda i: reader.Shape(i))
        if progress_callback is not None and file_node is not None:
            progress_callback(1, 1, file_node.get_leaf_nodes())
        return file_node

    def _read_brep(self, file_path: str, error_info: List[str],
                   progress_callback=None) -> Optional[GDataNode]:
        """Read a BREP (.brep) file.

        A BREP file contains a single TopoDS_Shape which may be a COMPOUND
        with multiple SOLIDs. It goes through _add_shape_to_node to expand
        the hierarchy (same as STEP/IGES), so each solid appears as a
        separate tree node.
        """
        shape = TopoDS_Shape()
        builder = BRep_Builder()
        if not breptools.Read(shape, file_path, builder):
            error_info.append(f"Failed to read BREP file: {file_path}")
            return None
        file_name = Path(file_path).stem
        file_node = GDataNode(NodeType.STEP_FILE, file_name)
        if not shape.IsNull():
            self._add_shape_to_node(shape, file_node, file_name, 1)
        if progress_callback is not None and file_node is not None:
            progress_callback(1, 1, file_node.get_leaf_nodes())
        return file_node

    def _read_stl(self, file_path: str, error_info: List[str],
                  progress_callback=None) -> Optional[GDataNode]:
        """Read an STL (.stl) file.

        STL is a mesh format with no B-Rep topology — the entire file
        represents a single triangle mesh (all parts merged into one shell).
        It is wrapped as a single child node.
        """
        shape = TopoDS_Shape()
        reader = StlAPI_Reader()
        if not reader.Read(shape, file_path):
            error_info.append(f"Failed to read STL file: {file_path}")
            return None
        file_node = self._build_single_shape_node(file_path, shape)
        if progress_callback is not None and file_node is not None:
            progress_callback(1, 1, file_node.get_leaf_nodes())
        return file_node

    # ── Tree builders ─────────────────────────────────────────────────

    def _build_multi_shape_node(self, file_path: str, shape_count: int,
                                get_shape_fn) -> GDataNode:
        """
        Build a file node with multiple child shapes (STEP, IGES).

        Each root-level shape from the reader becomes a child tree
        (potentially a compound with sub-shapes), using the same recursive
        _add_shape_to_node logic as the original STEP reader.
        """
        file_name = Path(file_path).stem
        file_node = GDataNode(NodeType.STEP_FILE, file_name)

        for i in range(1, shape_count + 1):
            shape = get_shape_fn(i)
            if shape.IsNull():
                continue
            self._add_shape_to_node(shape, file_node, file_name, i)

        return file_node

    def _build_single_shape_node(self, file_path: str,
                                 shape: TopoDS_Shape) -> GDataNode:
        """
        Build a file node from a single shape (BREP, STL).

        The single shape is wrapped as one child GEO_NODE.
        """
        file_name = Path(file_path).stem
        file_node = GDataNode(NodeType.STEP_FILE, file_name)

        if not shape.IsNull():
            baked = self._bake_location(shape, None)
            node_name = f"{file_name}_Shape_1"
            geo_node = GDataNode(NodeType.GEO_NODE, node_name)
            geo_node.shape = baked
            file_node.add_child(geo_node)

        return file_node

    def read_files(self, file_paths: List[str], error_info: List[str],
                   progress_callback=None) -> List[GDataNode]:
        """
        Batch-read multiple CAD files.

        Args:
            file_paths: List of file paths to read.
            error_info: List to append error messages to.
            progress_callback: Optional callable(current_step, total_steps)
                               forwarded to each individual read_file call.

        Returns:
            List of file nodes (one per successfully read file).
        """
        self._file_paths = file_paths
        file_nodes = []
        for fp in file_paths:
            node = self.read_file(fp, error_info, progress_callback)
            if node is not None:
                file_nodes.append(node)
        return file_nodes

    # ── Shape tree helpers (inherited from original STEPReader) ────────

    @staticmethod
    def _bake_location(shape: TopoDS_Shape,
                       accum_location: Optional[TopLoc_Location]) -> TopoDS_Shape:
        """
        Bake accumulated location transforms into the geometry so that
        all coordinates are in world space.
        """
        if accum_location is None or accum_location.IsIdentity():
            return shape
        trsf = accum_location.Transformation()
        shape_cleared = shape.Located(TopLoc_Location())
        transformer = BRepBuilderAPI_Transform(shape_cleared, trsf, True)
        return transformer.Shape()

    @staticmethod
    def _accumulate_locations(compound: TopoDS_Shape,
                              child: TopoDS_Shape,
                              parent_accum: Optional[TopLoc_Location]
                              ) -> TopLoc_Location:
        child_loc = child.Location()
        if parent_accum is not None:
            return parent_accum.Multiplied(child_loc)
        return child_loc

    def _add_shape_to_node(self, shape: TopoDS_Shape, parent_node: GDataNode,
                           file_name: str, index: int, depth: int = 0,
                           parent_accum: Optional[TopLoc_Location] = None):
        """
        Recursively add a shape to the node tree, preserving COMPOUND
        hierarchy and baking locations into leaf geometry.
        """
        shape_type = shape.ShapeType()

        if shape_type == TopAbs_COMPOUND:
            it = TopoDS_Iterator(shape)
            child_index = 0
            has_visible_children = False
            while it.More():
                child_index += 1
                child_shape = it.Value()
                child_type = child_shape.ShapeType()

                child_accum = self._accumulate_locations(shape, child_shape,
                                                         parent_accum)
                baked_child = self._bake_location(child_shape, child_accum)

                if child_type == TopAbs_COMPOUND:
                    compound_node = GDataNode(
                        NodeType.GEO_NODE,
                        f"{file_name}_Assembly_{index}_{child_index}"
                    )
                    compound_node.shape = baked_child
                    parent_node.add_child(compound_node)
                    self._add_shape_to_node(baked_child, compound_node,
                                            file_name, index, depth + 1,
                                            parent_accum=None)
                    has_visible_children = True

                elif child_type in (TopAbs_SOLID, TopAbs_SHELL):
                    type_name = "Solid" if child_type == TopAbs_SOLID else "Shell"
                    node_name = f"{file_name}_{type_name}_{child_index}"
                    geo_node = GDataNode(NodeType.GEO_NODE, node_name)
                    geo_node.shape = baked_child
                    parent_node.add_child(geo_node)
                    has_visible_children = True

                elif child_type in (TopAbs_FACE, TopAbs_EDGE):
                    pass

                else:
                    node_name = f"{file_name}_Shape_{child_index}"
                    geo_node = GDataNode(NodeType.GEO_NODE, node_name)
                    geo_node.shape = baked_child
                    parent_node.add_child(geo_node)
                    has_visible_children = True

                it.Next()

            if not has_visible_children:
                baked = self._bake_location(shape, parent_accum)
                node_name = f"{file_name}_Compound_{index}"
                geo_node = GDataNode(NodeType.GEO_NODE, node_name)
                geo_node.shape = baked
                parent_node.add_child(geo_node)

        elif shape_type in (TopAbs_SOLID, TopAbs_SHELL):
            baked = self._bake_location(shape, parent_accum)
            type_name = "Solid" if shape_type == TopAbs_SOLID else "Shell"
            node_name = f"{file_name}_{type_name}_{index}"
            geo_node = GDataNode(NodeType.GEO_NODE, node_name)
            geo_node.shape = baked
            parent_node.add_child(geo_node)

        else:
            baked = self._bake_location(shape, parent_accum)
            node_name = f"{file_name}_Shape_{index}"
            geo_node = GDataNode(NodeType.GEO_NODE, node_name)
            geo_node.shape = baked
            parent_node.add_child(geo_node)
