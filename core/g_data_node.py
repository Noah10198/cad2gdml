"""
GDataNode - geometry data node

Python counterpart of the C++ GDataNode; wraps geometry data and the logic
that operates on it. A node can be the root, a STEP file node or a geometry
entity node, and carries its TopoDS_Shape, AIS interactive object, colour,
material and related attributes.
"""

from enum import Enum
from typing import Optional, List

from OCC.Core.TopoDS import TopoDS_Shape
from OCC.Core.AIS import AIS_Shape
from OCC.Core.Quantity import Quantity_Color, Quantity_TOC_RGB
from PyQt6.QtCore import QObject, pyqtSignal


class NodeType(Enum):
    """Node type, mirroring C++ GEODATACENTER::NodeType"""
    DONT_CARE = 0
    ROOT_NODE = 1
    STEP_FILE = 2
    GEO_NODE = 3
    GEO_FILE = 4  # Generic file node for non-STEP formats (IGES, BREP, STL)


class GDataNode(QObject):
    """
    Geometry data node

    Wraps one node of the geometry tree: shape data, AIS object, colour,
    material and so on. A node may hold children, forming the tree shape.
    """

    # Signal: the node data changed
    data_changed = pyqtSignal()

    def __init__(self, node_type: NodeType = NodeType.DONT_CARE, name: str = ""):
        """
        Initialise a geometry data node.

        Args:
            node_type: node type
            name: node name
        """
        super().__init__()
        self._node_type = node_type
        self._name = name
        self._shape: Optional[TopoDS_Shape] = None
        self._base_shape: Optional[TopoDS_Shape] = None
        self._transform = None
        self._ais_shape: Optional[AIS_Shape] = None
        self._color: Optional[Quantity_Color] = None
        self._entry_id: str = ""
        self._material_name: str = ""
        self._mesh_file_name: str = ""
        self._parent: Optional['GDataNode'] = None
        self._children: List['GDataNode'] = []
        self._visible: bool = True

    # ---- properties ----

    @property
    def node_type(self) -> NodeType:
        return self._node_type

    @node_type.setter
    def node_type(self, val: NodeType):
        self._node_type = val

    @property
    def name(self) -> str:
        return self._name

    @name.setter
    def name(self, val: str):
        self._name = val

    @property
    def shape(self) -> Optional[TopoDS_Shape]:
        """Get the geometry shape."""
        return self._shape

    @shape.setter
    def shape(self, val: Optional[TopoDS_Shape]):
        self._shape = val

    @property
    def ais_shape(self) -> Optional[AIS_Shape]:
        """Get the AIS interactive shape."""
        return self._ais_shape

    @ais_shape.setter
    def ais_shape(self, val: Optional[AIS_Shape]):
        self._ais_shape = val

    @property
    def base_shape(self) -> Optional[TopoDS_Shape]:
        """Shape as imported, before any displacement is applied.

        Only file nodes use it (core/node_transform.py): when the placement is
        edited again the transform has to be recomputed from this original
        shape rather than accumulated on the previous result, so that the
        numbers in the dialog always mean "current placement" and Reset really
        returns to zero.
        """
        return self._base_shape

    @base_shape.setter
    def base_shape(self, val: Optional[TopoDS_Shape]):
        self._base_shape = val

    @property
    def transform(self):
        """Overall placement (TransformSpec) of this file node; None if never moved."""
        return self._transform

    @transform.setter
    def transform(self, val):
        self._transform = val

    @property
    def color(self) -> Optional[Quantity_Color]:
        return self._color

    @color.setter
    def color(self, val: Optional[Quantity_Color]):
        self._color = val

    @property
    def entry_id(self) -> str:
        """Get the entity ID, globally unique."""
        return self._entry_id

    @entry_id.setter
    def entry_id(self, val: str):
        self._entry_id = val

    @property
    def material_name(self) -> str:
        return self._material_name

    @material_name.setter
    def material_name(self, val: str):
        self._material_name = val

    @property
    def mesh_file_name(self) -> str:
        return self._mesh_file_name

    @mesh_file_name.setter
    def mesh_file_name(self, val: str):
        self._mesh_file_name = val

    @property
    def visible(self) -> bool:
        return self._visible

    @visible.setter
    def visible(self, val: bool):
        self._visible = val

    # ---- tree operations ----

    @property
    def parent(self) -> Optional['GDataNode']:
        return self._parent

    @property
    def children(self) -> List['GDataNode']:
        return self._children.copy()

    def add_child(self, child: 'GDataNode'):
        """Add a child node."""
        child._parent = self
        self._children.append(child)

    def remove_child(self, child: 'GDataNode'):
        """Remove a child node."""
        if child in self._children:
            self._children.remove(child)
            child._parent = None

    def get_child_count(self) -> int:
        """Get the number of children."""
        return len(self._children)

    def is_leaf(self) -> bool:
        """Whether this node is a leaf."""
        return len(self._children) == 0

    def get_all_descendants(self) -> List['GDataNode']:
        """Recursively collect every descendant node."""
        result = []
        for child in self._children:
            result.append(child)
            result.extend(child.get_all_descendants())
        return result

    def get_leaf_nodes(self) -> List['GDataNode']:
        """Recursively collect every leaf node."""
        result = []
        for child in self._children:
            if child.is_leaf():
                result.append(child)
            else:
                result.extend(child.get_leaf_nodes())
        return result

    def set_color_from_qcolor(self, qcolor):
        """
        Set the OCCT colour from a QColor.

        Args:
            qcolor: PyQt6 QColor object
        """
        r = qcolor.redF()
        g = qcolor.greenF()
        b = qcolor.blueF()
        self._color = Quantity_Color(r, g, b, Quantity_TOC_RGB)

    def __repr__(self) -> str:
        return f"GDataNode(name='{self._name}', type={self._node_type}, entry_id='{self._entry_id}')"
