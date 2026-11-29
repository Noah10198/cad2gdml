"""
MaterialsLib - material library management

Python counterpart of the C++ MaterialsLib; manages the global and the local
material library. Supports NIST standard materials plus user defined compound
and mixture materials, and provides CRUD and serialisation for them.
"""

from typing import Optional, List, Dict, Tuple
from dataclasses import dataclass, field
from enum import Enum


class MatCategory(Enum):
    """Material category, mirroring C++ EMaterial::MatCate"""
    CUSTOM = "Custom"       # user defined element
    COMPOUND = "Compound"   # compound (atomic ratio)
    MIXTURE = "Mixture"     # mixture (mass ratio)
    NO_CATE = "NoCate"      # uncategorised


@dataclass
class CompoundItem:
    """Constituent element of a compound, mirroring C++ CompoundItem"""
    ratio: int              # number-of-atoms ratio
    element_name: str       # element name / symbol
    z: float                # atomic number
    atom: float             # atomic weight

    @staticmethod
    def from_dict(data: dict) -> 'CompoundItem':
        return CompoundItem(
            ratio=data.get('ratio', 0),
            element_name=data.get('eleName', ''),
            z=data.get('z', 0.0),
            atom=data.get('atom', 0.0)
        )

    def to_dict(self) -> dict:
        return {
            'ratio': self.ratio,
            'eleName': self.element_name,
            'z': self.z,
            'atom': self.atom
        }


@dataclass
class MixtureItem:
    """Constituent element of a mixture, mirroring C++ MixtureItem"""
    ratio: float            # mass ratio (floating point)
    element_name: str       # element name / symbol
    z: float                # atomic number
    atom: float             # atomic weight

    @staticmethod
    def from_dict(data: dict) -> 'MixtureItem':
        return MixtureItem(
            ratio=data.get('ratio', 0.0),
            element_name=data.get('eleName', ''),
            z=data.get('z', 0.0),
            atom=data.get('atom', 0.0)
        )

    def to_dict(self) -> dict:
        return {
            'ratio': self.ratio,
            'eleName': self.element_name,
            'z': self.z,
            'atom': self.atom
        }


@dataclass
class CustomElement:
    """User defined element, mirroring C++ CustomElement"""
    mat_id: str             # unique identifier
    name: str               # element name, e.g. "Hydrogen"
    symbol: str             # element symbol, e.g. "H"
    number: int             # atomic number Z
    quality: float          # atomic mass

    def __post_init__(self):
        self._mat_cate = MatCategory.CUSTOM

    @property
    def mat_cate(self) -> MatCategory:
        return self._mat_cate

    @staticmethod
    def from_dict(data: dict) -> 'CustomElement':
        return CustomElement(
            mat_id=data.get('id', ''),
            name=data.get('name', ''),
            symbol=data.get('symbol', ''),
            number=data.get('number', 0),
            quality=data.get('quality', 0.0)
        )

    def to_dict(self) -> dict:
        return {
            'id': self.mat_id,
            'matCate': self.mat_cate.value,
            'name': self.name,
            'symbol': self.symbol,
            'number': self.number,
            'quality': self.quality,
        }


@dataclass
class CompoundMaterial:
    """Compound material, mirroring C++ CompoundMaterial"""
    mat_id: str             # unique identifier
    mat_name: str           # material name
    density: float          # density
    unit: str = "g/cm3"     # density unit
    items: List[CompoundItem] = field(default_factory=list)  # constituents (atomic ratio)

    def __post_init__(self):
        self._mat_cate = MatCategory.COMPOUND

    @property
    def mat_cate(self) -> MatCategory:
        return self._mat_cate

    @staticmethod
    def from_dict(data: dict) -> 'CompoundMaterial':
        return CompoundMaterial(
            mat_id=data.get('id', ''),
            mat_name=data.get('matName', ''),
            density=data.get('density', 0.0),
            unit=data.get('unit', 'g/cm3'),
            items=[CompoundItem.from_dict(item) for item in data.get('itemList', [])]
        )

    def to_dict(self) -> dict:
        return {
            'id': self.mat_id,
            'matCate': self.mat_cate.value,
            'matName': self.mat_name,
            'density': self.density,
            'unit': self.unit,
            'itemList': [item.to_dict() for item in self.items],
        }


@dataclass
class MixtureMaterial:
    """Mixture material, mirroring C++ MixtureMaterial"""
    mat_id: str             # unique identifier
    mat_name: str           # material name
    density: float          # density
    unit: str = "g/cm3"     # density unit
    items: List[MixtureItem] = field(default_factory=list)  # constituents (mass ratio)

    def __post_init__(self):
        self._mat_cate = MatCategory.MIXTURE

    @property
    def mat_cate(self) -> MatCategory:
        return self._mat_cate

    @staticmethod
    def from_dict(data: dict) -> 'MixtureMaterial':
        return MixtureMaterial(
            mat_id=data.get('id', ''),
            mat_name=data.get('matName', ''),
            density=data.get('density', 0.0),
            unit=data.get('unit', 'g/cm3'),
            items=[MixtureItem.from_dict(item) for item in data.get('itemList', [])]
        )

    def to_dict(self) -> dict:
        return {
            'id': self.mat_id,
            'matCate': self.mat_cate.value,
            'matName': self.mat_name,
            'density': self.density,
            'unit': self.unit,
            'itemList': [item.to_dict() for item in self.items],
        }


class MaterialsLib:
    """
    Material library manager (singleton)

    Python counterpart of the C++ MaterialsLib, managing:
    - user defined elements (CustomElement)
    - compound materials (CompoundMaterial) -- atomic ratio
    - mixture materials (MixtureMaterial) -- mass ratio
    - the selection state of the global NIST material list

    Control flags:
    - GDML_OUTPUT_ENABLED: set to False to stop the GDML printout on save
    """

    # ---- control flags ----
    GDML_OUTPUT_ENABLED: bool = True

    _instance: Optional['MaterialsLib'] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        # ---- local material library ----
        self._cust_ele_list: Dict[str, CustomElement] = {}      # id -> CustomElement
        self._comp_list: Dict[str, CompoundMaterial] = {}       # id -> CompoundMaterial
        self._mix_list: Dict[str, MixtureMaterial] = {}         # id -> MixtureMaterial

        # ---- selection state of the global material library ----
        self._ele_left_list: List[str] = []     # all available element names
        self._ele_right_list: List[str] = []    # element names already selected
        self._nist_left_list: List[str] = []    # all available NIST material names
        self._nist_right_list: List[str] = []   # NIST material names already selected

        # ---- internal state tracking ----
        self._counter_id = 0
        self._curr_mat_id: str = ""
        self._curr_mat_cate: MatCategory = MatCategory.NO_CATE
        self._add_flag: bool = True
        self._add_item_flag: bool = False

        # Initialise the default data.
        self._init_default_materials()
        self._init_default_local_materials()

    # ========== ID generation ==========

    def _next_id(self) -> str:
        self._counter_id += 1
        return f"mat_{self._counter_id}"

    # ========== custom element CRUD ==========

    def get_custom_element(self, mat_id: str) -> Optional[CustomElement]:
        return self._cust_ele_list.get(mat_id)

    def get_all_custom_elements(self) -> List[CustomElement]:
        return list(self._cust_ele_list.values())

    def add_custom_element(self, elem: CustomElement) -> bool:
        if elem.mat_id in self._cust_ele_list:
            return False
        if not elem.mat_id:
            elem.mat_id = self._next_id()
        self._cust_ele_list[elem.mat_id] = elem
        return True

    def delete_custom_element(self, mat_id: str) -> bool:
        return self._cust_ele_list.pop(mat_id, None) is not None

    # ========== compound CRUD ==========

    def get_compound(self, mat_id: str) -> Optional[CompoundMaterial]:
        return self._comp_list.get(mat_id)

    def get_all_compounds(self) -> List[CompoundMaterial]:
        return list(self._comp_list.values())

    def add_compound(self, mat: CompoundMaterial) -> bool:
        if mat.mat_id in self._comp_list:
            return False
        if not mat.mat_id:
            mat.mat_id = self._next_id()
        self._comp_list[mat.mat_id] = mat
        return True

    def delete_compound(self, mat_id: str) -> bool:
        return self._comp_list.pop(mat_id, None) is not None

    # ========== mixture CRUD ==========

    def get_mixture(self, mat_id: str) -> Optional[MixtureMaterial]:
        return self._mix_list.get(mat_id)

    def get_all_mixtures(self) -> List[MixtureMaterial]:
        return list(self._mix_list.values())

    def add_mixture(self, mat: MixtureMaterial) -> bool:
        if mat.mat_id in self._mix_list:
            return False
        if not mat.mat_id:
            mat.mat_id = self._next_id()
        self._mix_list[mat.mat_id] = mat
        return True

    def delete_mixture(self, mat_id: str) -> bool:
        return self._mix_list.pop(mat_id, None) is not None

    # ========== generic material operations ==========

    def get_all_local_materials(self) -> List[object]:
        """Get every local material (used by the UI list)."""
        result: List[object] = []
        result.extend(self._cust_ele_list.values())
        result.extend(self._comp_list.values())
        result.extend(self._mix_list.values())
        return result

    def get_local_material_names(self) -> List[str]:
        """Get the names of every local material."""
        names = []
        for ele in self._cust_ele_list.values():
            names.append(ele.name)
        for mat in self._comp_list.values():
            names.append(mat.mat_name)
        for mat in self._mix_list.values():
            names.append(mat.mat_name)
        return names

    def delete_material(self, mat_id: str) -> bool:
        """Delete any kind of material by ID."""
        return (self._cust_ele_list.pop(mat_id, None) is not None
                or self._comp_list.pop(mat_id, None) is not None
                or self._mix_list.pop(mat_id, None) is not None)

    def update_local_material(self, mat) -> bool:
        """Overwrite an existing local material in place, keeping its mat_id.

        Used when a saved material is re-opened for editing: the id is kept so
        nothing else has to track a change, and a category switch simply moves
        the entry to the other store.
        """
        if not mat.mat_id:
            mat.mat_id = self._next_id()
        self.delete_material(mat.mat_id)
        if isinstance(mat, CompoundMaterial):
            self._comp_list[mat.mat_id] = mat
        elif isinstance(mat, MixtureMaterial):
            self._mix_list[mat.mat_id] = mat
        else:
            return False
        return True

    @staticmethod
    def to_gdml_string(mat) -> str:
        """
        Convert a local material into a GDML string used for validation.

        Format reference:
          compound: <material name="Water" formula="H2O"><D value="1.0"/><composite n="2" ref="H"/><composite n="1" ref="O"/></material>
          mixture:  <material name="Air"><D value="0.00129"/><fraction n="0.7" ref="N"/><fraction n="0.3" ref="O"/></material>
        """
        import xml.etree.ElementTree as ET
        from xml.dom import minidom

        if isinstance(mat, CustomElement):
            elem = ET.Element("element", {
                "name": mat.name,
                "formula": mat.symbol,
                "Z": str(int(mat.number)),
            })
            ET.SubElement(elem, "atom", {"value": str(mat.quality)})
            return minidom.parseString(ET.tostring(elem, encoding="unicode")).toprettyxml(indent="  ")

        elif isinstance(mat, CompoundMaterial):
            # Derive chemical formula from items, in user-specified order
            # e.g. items=[O(1), H(2)] → "OH2"; items=[H(2), O(1)] → "H2O"
            formula_parts = []
            for item in mat.items:
                if item.ratio == 1:
                    formula_parts.append(item.element_name)
                else:
                    formula_parts.append(f"{item.element_name}{item.ratio}")
            formula = "".join(formula_parts) if formula_parts else mat.mat_name
            mat_elem = ET.Element("material", {"name": mat.mat_name, "formula": formula})
            ET.SubElement(mat_elem, "D", {
                "value": f"{mat.density:.4f}",
            })
            for item in mat.items:
                ET.SubElement(mat_elem, "composite", {
                    "n": str(int(item.ratio)),
                    "ref": item.element_name,
                })
            return minidom.parseString(ET.tostring(mat_elem, encoding="unicode")).toprettyxml(indent="  ")

        elif isinstance(mat, MixtureMaterial):
            mat_elem = ET.Element("material", {"name": mat.mat_name})
            ET.SubElement(mat_elem, "D", {
                "value": f"{mat.density:.4f}",
                "unit": mat.unit,
            })
            for item in mat.items:
                ET.SubElement(mat_elem, "fraction", {
                    "n": f"{item.ratio:.4f}",
                    "ref": item.element_name,
                })
            return minidom.parseString(ET.tostring(mat_elem, encoding="unicode")).toprettyxml(indent="  ")

        return ""

    # ========== JSON persistence ==========

    def local_materials_to_dict(self) -> dict:
        """All local materials -> serialisable dict (custom_elements/compounds/mixtures)."""
        return {
            "custom_elements": [e.to_dict() for e in self._cust_ele_list.values()],
            "compounds": [c.to_dict() for c in self._comp_list.values()],
            "mixtures": [m.to_dict() for m in self._mix_list.values()],
        }

    def save_local_materials_to_json(self, filepath: str) -> bool:
        """Save every local material to a JSON file."""
        import json
        data = self.local_materials_to_dict()
        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            return True
        except Exception:
            return False

    def load_local_materials_from_json(self, filepath: str) -> int:
        """Load local materials from a JSON file, overwriting the current library."""
        import json
        self._cust_ele_list.clear()
        self._comp_list.clear()
        self._mix_list.clear()
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            count = 0
            for d in data.get("custom_elements", []):
                e = CustomElement.from_dict(d)
                self._cust_ele_list[e.mat_id] = e
                count += 1
            for d in data.get("compounds", []):
                c = CompoundMaterial.from_dict(d)
                self._comp_list[c.mat_id] = c
                count += 1
            for d in data.get("mixtures", []):
                m = MixtureMaterial.from_dict(d)
                self._mix_list[m.mat_id] = m
                count += 1
            return count
        except Exception:
            return 0

    def _next_unique_id(self, taken: set) -> str:
        """Same as ``_next_id()`` but guaranteed not to clash with an id in ``taken``.

        ``add_*`` only allocates an id when mat_id is empty and does not check
        for clashes first, so a ``_counter_id`` that lags behind the already
        loaded ids would silently overwrite existing materials.
        """
        while True:
            mat_id = self._next_id()
            if mat_id not in taken:
                return mat_id

    def merge_local_materials_from_dict(self, data: dict) -> Tuple[int, int]:
        """Merge local materials in; existing entries are always kept.

        Entries with a duplicate name are skipped (the definition already in
        the library wins); all source ids are dropped and reallocated, so the
        ``mat_1`` exported by different projects cannot overwrite each other.

        Args:
            data: dict containing custom_elements / compounds / mixtures.

        Returns:
            ``(added, skipped)``.
        """
        if not isinstance(data, dict):
            return 0, 0

        taken = (set(self._cust_ele_list)
                 | set(self._comp_list)
                 | set(self._mix_list))
        known = {n.strip() for n in self.get_local_material_names() if n}
        added = 0
        skipped = 0

        def _merge_into(raw, cls, name_of, add):
            nonlocal added, skipped
            try:
                mat = cls.from_dict(raw)
            except Exception:
                skipped += 1
                return
            name = (name_of(mat) or "").strip()
            if not name or name in known:
                skipped += 1
                return
            mat.mat_id = self._next_unique_id(taken)
            taken.add(mat.mat_id)
            if add(mat):
                known.add(name)
                added += 1
            else:
                skipped += 1

        for raw in data.get("custom_elements") or []:
            _merge_into(raw, CustomElement, lambda m: m.name,
                        self.add_custom_element)
        for raw in data.get("compounds") or []:
            _merge_into(raw, CompoundMaterial, lambda m: m.mat_name,
                        self.add_compound)
        for raw in data.get("mixtures") or []:
            _merge_into(raw, MixtureMaterial, lambda m: m.mat_name,
                        self.add_mixture)

        return added, skipped

    def get_mat_cate_by_id(self, mat_id: str) -> MatCategory:
        """Get the material category from an ID."""
        if mat_id in self._cust_ele_list:
            return MatCategory.CUSTOM
        if mat_id in self._comp_list:
            return MatCategory.COMPOUND
        if mat_id in self._mix_list:
            return MatCategory.MIXTURE
        return MatCategory.NO_CATE

    # ========== global library selection state ==========

    def get_ele_left_list(self) -> List[str]:
        return self._ele_left_list

    def set_ele_left_list(self, names: List[str]):
        self._ele_left_list = names[:]

    def get_ele_right_list(self) -> List[str]:
        return self._ele_right_list

    def set_ele_right_list(self, names: List[str]):
        self._ele_right_list = names[:]

    def get_nist_left_list(self) -> List[str]:
        return self._nist_left_list

    def set_nist_left_list(self, names: List[str]):
        self._nist_left_list = names[:]

    def get_nist_right_list(self) -> List[str]:
        return self._nist_right_list

    def set_nist_right_list(self, names: List[str]):
        self._nist_right_list = names[:]

    # ========== internal state ==========

    def set_curr_mat_id(self, mat_id: str):
        self._curr_mat_id = mat_id

    def get_curr_mat_id(self) -> str:
        return self._curr_mat_id

    def set_add_flag(self, flag: bool):
        self._add_flag = flag

    def get_add_flag(self) -> bool:
        return self._add_flag

    # ========== element data ==========

    # All element data loaded from element.xml: symbol -> (Z, atom)
    _ELEMENT_DB: Dict[str, Tuple[float, float]] = {}

    @classmethod
    def load_elements_from_xml(cls, xml_path: str) -> int:
        """Load the element data from element.xml."""
        import xml.etree.ElementTree as ET
        count = 0
        cls._ELEMENT_DB.clear()
        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()
            for elem in root.iter('element'):
                formula = elem.get('formula', '')
                z_str = elem.get('Z', '0')
                atom_elem = elem.find('atom')
                atom_str = atom_elem.get('value', '0') if atom_elem is not None else '0'
                try:
                    z = float(z_str)
                    atom = float(atom_str)
                except ValueError:
                    continue
                cls._ELEMENT_DB[formula] = (z, atom)
                count += 1
        except Exception:
            pass
        return count

    @staticmethod
    def get_z_and_atom_by_element_name(name: str) -> Tuple[float, float]:
        """Look up the atomic number and atomic weight of an element name."""
        return MaterialsLib._ELEMENT_DB.get(name, (0, 0.0))

    @classmethod
    def get_all_element_symbols(cls) -> List[str]:
        """Get every available element symbol, sorted by atomic number."""
        return sorted(cls._ELEMENT_DB.keys(), key=lambda s: cls._ELEMENT_DB[s][0])

    # ========== material lookup ==========

    def get_material_by_name(self, mat_name: str):
        """Look a material up by name (NIST / custom element / compound / mixture)."""
        # Search the local library first.
        for ele in self._cust_ele_list.values():
            if ele.name == mat_name or ele.symbol == mat_name:
                return ele
        for mat in self._comp_list.values():
            if mat.mat_name == mat_name:
                return mat
        for mat in self._mix_list.values():
            if mat.mat_name == mat_name:
                return mat
        # Look in the NIST list.
        if mat_name in self._nist_right_list:
            return {"name": mat_name, "category": "NIST"}
        return None

    def get_all_global_materials(self):
        """Get the names of all selected NIST materials (legacy interface)."""
        return self._nist_right_list[:]

    # ========== default NIST materials ==========

    def _init_default_materials(self):
        """Initialise the default NIST materials (7 common ones as a fallback)."""
        defaults = [
            ("G4_AIR", 0.001205, "Air (dry, near sea level)"),
            ("G4_Al", 2.699, "Aluminum"),
            ("G4_Cu", 8.96, "Copper"),
            ("G4_Si", 2.329, "Silicon"),
            ("G4_WATER", 1.0, "Water"),
            ("G4_POLYETHYLENE", 0.94, "Polyethylene"),
            ("G4_Galactic", 1e-25, "Galactic vacuum"),
        ]
        self._nist_left_list = [name for name, _, _ in defaults]
        # Select all of them by default.
        self._nist_right_list = self._nist_left_list[:]

    def _init_default_local_materials(self):
        """Add default local materials matching C++ initLocalMaterial()."""
        # Default compound: water (H2O)
        h_z, h_atom = self.get_z_and_atom_by_element_name("H")
        o_z, o_atom = self.get_z_and_atom_by_element_name("O")
        water = CompoundMaterial(
            mat_id=self._next_id(),
            mat_name="water",
            density=1.0,
            unit="g/cm3",
            items=[
                CompoundItem(ratio=2, element_name="H", z=h_z, atom=h_atom),
                CompoundItem(ratio=1, element_name="O", z=o_z, atom=o_atom),
            ],
        )
        self.add_compound(water)

        # Default mixture: air (N 0.7, O 0.3)
        n_z, n_atom = self.get_z_and_atom_by_element_name("N")
        air = MixtureMaterial(
            mat_id=self._next_id(),
            mat_name="air_user",
            density=0.00129,
            unit="g/cm3",
            items=[
                MixtureItem(ratio=0.7, element_name="N", z=n_z, atom=n_atom),
                MixtureItem(ratio=0.3, element_name="O", z=o_z, atom=o_atom),
            ],
        )
        self.add_mixture(air)

    def load_nist_from_file(self, filepath: str) -> int:
        """Load every G4_ material from nist.txt into the global NIST list.

        Args:
            filepath: path of nist.txt.

        Returns:
            number of materials loaded.
        """
        loaded = []
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                for line in f:
                    name = line.strip()
                    if name and name.startswith("G4_"):
                        loaded.append(name)
        except (FileNotFoundError, IOError):
            print(f"Warning: Could not load NIST file: {filepath}")
            return 0

        if loaded:
            self._nist_left_list = loaded[:]
            self._nist_right_list = loaded[:]

        return len(loaded)

    # ========== serialisation ==========

    def clear(self):
        """Clear all material data."""
        self._cust_ele_list.clear()
        self._comp_list.clear()
        self._mix_list.clear()
        self._ele_left_list.clear()
        self._ele_right_list.clear()
        self._nist_left_list.clear()
        self._nist_right_list.clear()
        self._init_default_materials()
        self._init_default_local_materials()

    def to_dict(self) -> dict:
        """Serialise to a dict."""
        return {
            'customElements': {k: v.to_dict() for k, v in self._cust_ele_list.items()},
            'compounds': {k: v.to_dict() for k, v in self._comp_list.items()},
            'mixtures': {k: v.to_dict() for k, v in self._mix_list.items()},
            'eleLeft': self._ele_left_list,
            'eleRight': self._ele_right_list,
            'nistLeft': self._nist_left_list,
            'nistRight': self._nist_right_list,
        }

    def from_dict(self, data: dict):
        """Restore the data from a dict."""
        self.clear()
        for k, v in data.get('customElements', {}).items():
            self._cust_ele_list[k] = CustomElement.from_dict(v)
        for k, v in data.get('compounds', {}).items():
            self._comp_list[k] = CompoundMaterial.from_dict(v)
        for k, v in data.get('mixtures', {}).items():
            self._mix_list[k] = MixtureMaterial.from_dict(v)
        self._ele_left_list = data.get('eleLeft', [])
        self._ele_right_list = data.get('eleRight', [])
        self._nist_left_list = data.get('nistLeft', [])
        self._nist_right_list = data.get('nistRight', [])
