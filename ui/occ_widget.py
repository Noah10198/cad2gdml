"""
WidgetOCC - OCC 3D display widget.

Wraps Open CASCADE's 3D display pipeline using pythonocc-core.
Provides CAD model visualization with interactive controls:
- Mouse: left rotate, middle pan, wheel zoom
- Graduated trihedron (the ruler) plus a corner XYZ axis
- Origin markers with RGB coordinate lines
"""

from typing import Optional, Dict, List, Tuple

from PyQt6.QtWidgets import QWidget, QVBoxLayout
from PyQt6.QtCore import Qt, pyqtSignal, QPoint, QEvent
from PyQt6.QtGui import QPaintEngine

from OCC.Display.backend import load_backend
load_backend("pyqt6")

from OCC.Core.AIS import (
    AIS_InteractiveContext, AIS_Shape, AIS_Shaded, AIS_WireFrame,
    AIS_Point, AIS_TextLabel,
    AIS_SelectionScheme_Replace, AIS_SOP_NothingSelected
)
from OCC.Core.Geom import Geom_CartesianPoint
from OCC.Core.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCC.Core.Quantity import (
    Quantity_Color, Quantity_NOC_RED, Quantity_NOC_GREEN,
    Quantity_NOC_BLUE1, Quantity_NOC_GRAY,
    Quantity_NOC_WHITE, Quantity_NOC_YELLOW,
    Quantity_TOC_RGB
)
from OCC.Core.Graphic3d import (
    Graphic3d_Camera, Graphic3d_ClipPlane, Graphic3d_GraduatedTrihedron,
    Graphic3d_Vec2i
)
from OCC.Core.Aspect import Aspect_TOTP_LEFT_LOWER
from OCC.Core.V3d import (
    V3d_ZBUFFER, V3d_X, V3d_Y, V3d_Z,
    V3d_TypeOfOrientation_Zup_Front,
    V3d_TypeOfOrientation_Zup_Right,
    V3d_TypeOfOrientation_Zup_Top,
)
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCC.Core.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCC.Core.BRep import BRep_Builder
from OCC.Core.Prs3d import Prs3d_LineAspect
from OCC.Core.Aspect import Aspect_TOL_SOLID

from core.materials_lib import MaterialsLib
from utils.occ_quiet import new_viewer, occ_quiet


class ViewMode:
    """View display mode constants."""
    WIRE = 0
    SOLID = 1


# How a highlighted object is drawn (see WidgetOCC.highlight_shapes).
# The colour is painted onto the shapes rather than handed to OCCT's own
# highlight: that one only redraws the object's edges, which on a shaded,
# half-transparent model is invisible whatever colour it is given.
# These two values are the whole tuning surface.
HIGHLIGHT_COLOR = Quantity_Color(Quantity_NOC_YELLOW)
HIGHLIGHT_TRANSPARENCY = 0.0

# Letter colour of the corner XYZ axis and of the origin label. The arrows keep
# the conventional red/green/blue in both themes; only the text has to flip,
# because OCCT paints the whole triedron -- arrows *and* letters -- in the one
# colour handed to TriedronDisplay (it used to be gold, which on the light
# background read as pale yellow on near-white). On the light background the
# letters are plain black: the near-black that was tried first still read as
# grey at this size, partly because the glyphs are thin.
TRITEDRON_TEXT_DARK = Quantity_Color(0.96, 0.96, 0.96, Quantity_TOC_RGB)
TRITEDRON_TEXT_LIGHT = Quantity_Color(0.0, 0.0, 0.0, Quantity_TOC_RGB)

# Face boundaries drawn by the Edges switch. One shade for both themes: the parts
# are pastel-coded, so a neutral dark reads on every one of them.
EDGE_COLOR = Quantity_Color(0.20, 0.20, 0.24, Quantity_TOC_RGB)

# View presets, as the orientation whose axis points at the camera. Z is up, so
# these are the Zup variants: they set the up direction as well as the direction
# of view, which a bare SetProj(x, y, z) would leave to whatever it was before.
VIEW_PRESETS = {
    "X": V3d_TypeOfOrientation_Zup_Right,
    "Y": V3d_TypeOfOrientation_Zup_Front,
    "Z": V3d_TypeOfOrientation_Zup_Top,
}

# How far the pointer may travel with the button down and still count as a
# click. Without a threshold every press turned into a rotation on the first
# mouse-move event -- a real click always jitters a pixel or two -- so the
# click never reached the picking code at all.
CLICK_TOLERANCE = 3

# What a cut part is filled with. Neutral grey: the parts are pastel-coded, and
# a cap in the part's own colour would read as solid material behind the cut.
CLIP_CAP_COLOR = Quantity_Color(0.60, 0.60, 0.64, Quantity_TOC_RGB)

# The three cut directions: the index of the coordinate the plane is
# perpendicular to, and the normal that points into the half being removed. All
# three keep the low side, so the depth slider means the same thing for each.
CLIP_AXES = {
    "X": (0, gp_Dir(-1.0, 0.0, 0.0)),
    "Y": (1, gp_Dir(0.0, -1.0, 0.0)),
    "Z": (2, gp_Dir(0.0, 0.0, -1.0)),
}

# The axis grows with this: it scales the arrows, and it is a fraction of the
# viewport, so the corner marker keeps its proportions at any window size. The
# letters do *not* follow it -- OCCT draws them at a size of its own, and no API
# reaches that height (Prs3d_TextAspect.SetHeight is accepted but ignored).
TRITEDRON_SCALE = 0.18

# Face of the letters. OCCT's default is a hairline font that reads as a grey
# smudge on the light background; Arial is what gdmlEditor's captions look like
# (those are VTK text, 24 px, ordinary sans-serif).
TRITEDRON_FONT = "Arial"


class WidgetOCC(QWidget):
    """OCC 3D display widget with OCC 3D viewport."""

    sig_shape_selected = pyqtSignal(object)

    def __init__(self, library: MaterialsLib, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._library = library
        self._dark_bg = True

        self._display = new_viewer()
        self._inited = False
        self._native_window_id: Optional[int] = None

        self._displayed_shapes: Dict[str, AIS_Shape] = {}
        self._highlight_backup: Optional[Tuple[AIS_Shape, Quantity_Color,
                                               float]] = None

        self._view_operation = 0
        self._last_mouse_pos: Optional[QPoint] = None
        self._press_pos: Optional[QPoint] = None
        self._current_mode = AIS_Shaded
        # The cutting plane of the view bar's Clip switch, built on first use and
        # then only moved: adding a plane to the view rebuilds every presentation.
        self._clip_plane = None

        self._axis_origin: Optional[AIS_Point] = None
        self._axis_origin_lines: List[AIS_Shape] = []
        self._axis_origin_label: Optional[AIS_TextLabel] = None
        # The graduated trihedron (the ruler in the corner) and whether it is
        # meant to be on screen -- see set_trihedron_visible.
        self._trihedron = None
        self._trihedron_visible = True

        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

    # ---- Display lifecycle ----

    def _ensure_display_valid(self) -> bool:
        try:
            current_win_id = int(self.winId())
        except Exception:
            return False
        if self._display is None:
            # shutdown() released the viewer; recreate it so the widget can be
            # revived instead of raising on a dead reference.
            self._display = new_viewer()
            self._inited = False
        needs_reinit = False
        if self._inited:
            if self._native_window_id != current_win_id:
                needs_reinit = True
            else:
                try:
                    _ = self._display.Context
                except Exception:
                    needs_reinit = True
        if needs_reinit or not self._inited:
            try:
                was_inited = self._inited
                with occ_quiet():
                    self._display.Create(
                        window_handle=current_win_id, parent=self,
                        display_glinfo=False)
                if not was_inited:
                    # The main viewport reports the OpenGL capabilities it runs
                    # on, once, on the real console; every later one stays quiet.
                    self._display.GlInfo()
                self._display.SetModeShaded()
                if self._dark_bg:
                    bg = Quantity_Color(0.12, 0.12, 0.18, Quantity_TOC_RGB)
                else:
                    bg = Quantity_Color(0.95, 0.95, 0.95, Quantity_TOC_RGB)
                self._display.View.SetBackgroundColor(bg)
                self._display.View.SetProj(1, 0, 1)
                self._display.View.FitAll()
                self._native_window_id = current_win_id
                self._inited = True
                self._init_axis()
                self._show_triedron()
                self._re_display_all_stored_shapes()
            except Exception as e:
                print(f"[OCC] Re-init failed: {e}", flush=True)
                return False
        return self._inited

    def set_dark_theme(self, is_dark: bool):
        self._dark_bg = is_dark
        if not self._inited:
            return
        try:
            if is_dark:
                self.View.SetBackgroundColor(
                    Quantity_Color(0.12, 0.12, 0.18, Quantity_TOC_RGB))
            else:
                self.View.SetBackgroundColor(
                    Quantity_Color(0.95, 0.95, 0.95, Quantity_TOC_RGB))
            # Arrow colours are readable on both backgrounds, the letters are not:
            # re-tint them for the theme that is now in force.
            trihedron = self.View.Trihedron()
            if trihedron is not None:
                trihedron.SetLabelsColor(self._triedron_text_color())
            if self._axis_origin_label is not None:
                self._axis_origin_label.SetColor(self._triedron_text_color())
                self.Context.Redisplay(self._axis_origin_label, False)
            self.View.Update()
        except Exception:
            pass

    def _re_display_all_stored_shapes(self):
        for ais in self._displayed_shapes.values():
            try:
                self.Context.Display(ais, False)
            except Exception:
                pass
        try:
            self.Context.UpdateCurrentViewer()
            self._display.FitAll()
        except Exception:
            pass

    def paintEngine(self) -> QPaintEngine:
        return None

    def showEvent(self, event):
        super().showEvent(event)
        self._ensure_display_valid()

    def paintEvent(self, event):
        if self._inited:
            try:
                self.View.MustBeResized()
            except Exception:
                pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._inited:
            try:
                self.View.MustBeResized()
            except Exception:
                pass

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            old_state = event.oldState()
            new_state = self.windowState()
            if (old_state & Qt.WindowState.WindowMinimized) and not (new_state & Qt.WindowState.WindowMinimized):
                self._ensure_display_valid()
                if self._inited:
                    try:
                        self.View.MustBeResized()
                        self._display.Context.UpdateCurrentViewer()
                    except Exception:
                        pass

    @property
    def Context(self) -> AIS_InteractiveContext:
        self._ensure_display_valid()
        return self._display.Context

    @property
    def Viewer(self):
        self._ensure_display_valid()
        return self._display.Viewer

    @property
    def View(self):
        self._ensure_display_valid()
        return self._display.View

    def _triedron_text_color(self) -> Quantity_Color:
        """Letter colour for the corner XYZ axis, readable on the current background."""
        return TRITEDRON_TEXT_DARK if self._dark_bg else TRITEDRON_TEXT_LIGHT

    def _tighten_triedron_labels(self, trihedron):
        """Put the X/Y/Z letters in a normal sans-serif face.

        V3d_Trihedron carries one Prs3d_TextAspect per axis -- LabelAspect(axe)
        -- and its font is a real knob: OCCT's default face has hairline strokes
        that read as a grey smudge in black on the light background. Its height
        is not: OCCT sizes these glyphs itself, so only the whole-axis scale
        moves them. Weight is not reachable either, the setter wants a
        Font_FontAspect enum and this pythonocc build ships no Font module.
        """
        try:
            for axe in (V3d_X, V3d_Y, V3d_Z):
                trihedron.LabelAspect(axe).SetFont(TRITEDRON_FONT)
        except Exception as e:
            print(f"[OCC] triedron label font: {e}", flush=True)

    def _show_triedron(self):
        """Set up the XYZ axis in the bottom-left corner.

        V3d_View.TriedronDisplay takes a single colour for the whole axis, so
        arrows and letters end up the same shade -- it was gold, which reads as
        pale yellow on the light background. The axis is created here and then
        restyled: the arrows keep the conventional red/green/blue, the letters
        take a colour that contrasts with the current background, and they are
        re-faced in bold Arial so they stay legible at this size.
        """
        try:
            self.View.TriedronDisplay(
                Aspect_TOTP_LEFT_LOWER,
                Quantity_Color(Quantity_NOC_WHITE),
                TRITEDRON_SCALE, V3d_ZBUFFER
            )
            trihedron = self.View.Trihedron()
            if trihedron is not None:
                # Font first: SetLabelsColor() invalidates the presentation, so
                # the rebuild that follows picks up the new face as well.
                self._tighten_triedron_labels(trihedron)
                trihedron.SetArrowsColor(
                    Quantity_Color(Quantity_NOC_RED),
                    Quantity_Color(Quantity_NOC_GREEN),
                    Quantity_Color(Quantity_NOC_BLUE1))
                trihedron.SetLabelsColor(self._triedron_text_color())
            self.View.Redraw()
        except Exception as e:
            print(f"[OCC] triedron error: {e}", flush=True)

    def _init_axis(self):
        if not self._ensure_display_valid():
            return
        try:
            origin = gp_Pnt(0, 0, 0)
            red = Quantity_Color(1.0, 0.0, 0.0, Quantity_TOC_RGB)
            green = Quantity_Color(0.0, 1.0, 0.0, Quantity_TOC_RGB)
            blue = Quantity_Color(0.0, 0.0, 1.0, Quantity_TOC_RGB)
            self._axis_origin = AIS_Point(Geom_CartesianPoint(origin))
            self.Context.Display(self._axis_origin, False)
            self._create_origin_markers(30.0, red, green, blue)
            self._axis_origin_label = AIS_TextLabel()
            self._axis_origin_label.SetText("O")
            self._axis_origin_label.SetPosition(gp_Pnt(0, 0, 0))
            self._axis_origin_label.SetColor(self._triedron_text_color())
            try:
                self._axis_origin_label.SetFont("Arial")
                self._axis_origin_label.SetHeight(20)
            except Exception:
                pass
            self.Context.Display(self._axis_origin_label, False)
            trihedron = Graphic3d_GraduatedTrihedron()
            trihedron.SetArrowsLength(0.1)
            trihedron.SetGridColor(Quantity_Color(Quantity_NOC_GRAY))
            trihedron.SetDrawGrid(self._trihedron_visible)
            trihedron.SetDrawAxes(self._trihedron_visible)
            trihedron.SetNamesFont("Arial")
            trihedron.SetNamesSize(20)
            trihedron.SetValuesFont("Arial")
            trihedron.SetValuesSize(16)
            self._trihedron = trihedron
            self.View.GraduatedTrihedronDisplay(trihedron)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] _init_axis error: {e}", flush=True)

    def _create_origin_markers(self, length: float, red=None, green=None, blue=None):
        if red is None:
            red = Quantity_Color(1.0, 0.0, 0.0, Quantity_TOC_RGB)
        if green is None:
            green = Quantity_Color(0.0, 1.0, 0.0, Quantity_TOC_RGB)
        if blue is None:
            blue = Quantity_Color(0.0, 0.0, 1.0, Quantity_TOC_RGB)
        try:
            for g in self._axis_origin_lines:
                try:
                    self.Context.Remove(g, False)
                except Exception:
                    pass
            self._axis_origin_lines = []
        except Exception:
            pass
        origin = gp_Pnt(0, 0, 0)
        x_line = self._make_edge_ais(origin, gp_Pnt(length, 0, 0), red, 0.5)
        y_line = self._make_edge_ais(origin, gp_Pnt(0, length, 0), green, 0.5)
        z_line = self._make_edge_ais(origin, gp_Pnt(0, 0, length), blue, 0.5)
        for ais in [x_line, y_line, z_line]:
            if ais is not None:
                try:
                    self.Context.Display(ais, False)
                    self._axis_origin_lines.append(ais)
                except Exception:
                    pass

    def _make_edge_ais(self, p1: gp_Pnt, p2: gp_Pnt, color, width: float = 1.0):
        try:
            edge = BRepBuilderAPI_MakeEdge(p1, p2).Edge()
            builder = BRep_Builder()
            compound = TopoDS_Compound()
            builder.MakeCompound(compound)
            builder.Add(compound, edge)
            ais = AIS_Shape(compound)
            ais.SetDisplayMode(AIS_WireFrame)
            line_aspect = Prs3d_LineAspect(color, Aspect_TOL_SOLID, width)
            ais.Attributes().SetLineAspect(line_aspect)
            return ais
        except Exception:
            return None

    # ---- Cleanup ----

    def shutdown(self):
        """Properly release OCC display/OpenGL context before the parent window
        is destroyed, preventing 'wglMakeCurrent() has failed' errors.

        The three calls go from the outside in: the geometry, then the view,
        then the viewer itself -- Viewer.Remove() is what suppresses the
        viewer and tears down its window and GL context. Leaving that last one
        to the C++ destructor is what lets the context outlive its device.
        _displayed_shapes is kept on purpose: _re_display_all_stored_shapes
        needs it if _ensure_display_valid revives the widget.
        """
        self._inited = False
        if self._display is not None:
            try:
                self._display.Context.RemoveAll(True)
            except Exception:
                pass
            try:
                self._display.View.Remove()
            except Exception:
                pass
            try:
                self._display.Viewer.Remove()
            except Exception:
                pass
        self._display = None

    # ---- Shape display API ----

    def add_shape(self, ais_shape: AIS_Shape, color: Optional[Quantity_Color] = None,
                  update: bool = True, name: Optional[str] = None):
        if ais_shape is None:
            return
        if not self._ensure_display_valid():
            return
        try:
            if color is not None:
                ais_shape.SetColor(color)
            self.Context.Display(ais_shape, not update)
            key = name or f"_shape_{len(self._displayed_shapes)}"
            self._displayed_shapes[key] = ais_shape
            if update:
                self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] add_shape error: {e}", flush=True)

    def update_shape(self, ais_shape: AIS_Shape, new_shape: TopoDS_Shape,
                     update: bool = True) -> bool:
        """Show a different shape under the same AIS object.

        The object keeps everything that is not geometry -- colour,
        transparency, display mode -- which is why the model transform goes
        through here instead of erasing and re-adding: the part keeps the colour
        it was given. False means this object would not take the new shape, and
        the caller should fall back to a fresh AIS_Shape (see
        MainWindow._replace_displayed_shape).
        """
        if ais_shape is None or new_shape is None:
            return False
        if not self._ensure_display_valid():
            return False
        try:
            ais_shape.SetShape(new_shape)
            self.Context.Redisplay(ais_shape, not update)
            if update:
                self.Context.UpdateCurrentViewer()
            return True
        except Exception as e:
            print(f"[OCC] update_shape error: {e}", flush=True)
            return False

    def remove_shape(self, ais_shape: AIS_Shape, update: bool = True):
        if ais_shape is None:
            return
        if not self._ensure_display_valid():
            return
        try:
            self.Context.Remove(ais_shape, not update)
            if update:
                self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    def erase_shape(self, ais_shape: AIS_Shape, update: bool = True):
        """Remove shape from both the OCC display and internal tracking dict."""
        if ais_shape is None:
            return
        # Clean up internal dict
        for key in list(self._displayed_shapes.keys()):
            if self._displayed_shapes[key] is ais_shape:
                del self._displayed_shapes[key]
                break
        # Remove from OCC context
        self.remove_shape(ais_shape, update)

    def set_shape_visible(self, ais_shape: AIS_Shape, visible: bool, update: bool = True):
        if ais_shape is None:
            return
        if not self._ensure_display_valid():
            return
        try:
            if visible:
                self.Context.Display(ais_shape, not update)
            else:
                self.Context.Erase(ais_shape, not update)
            if update:
                self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    def set_shape_color(self, ais_shape: AIS_Shape, color: Quantity_Color):
        if ais_shape is None:
            return
        if not self._ensure_display_valid():
            return
        # Forget this shape's highlight backup: it holds the colour that is
        # being replaced right now, so restoring it later would undo this call.
        if self._highlight_backup is not None \
                and self._highlight_backup[0] is ais_shape:
            self._highlight_backup = None
        try:
            ais_shape.SetColor(color)
            self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    def fresh(self):
        if not self._ensure_display_valid():
            return
        try:
            self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    def fit_all(self):
        if not self._ensure_display_valid():
            return
        try:
            self._display.FitAll()
        except Exception:
            pass

    def set_trihedron_visible(self, visible: bool):
        """Show or hide the graduated trihedron -- the ruler in the corner.

        Its tick values and grid pitch are rebuilt by OCCT from the bounding box
        of everything on screen, on every redraw, so anything that moves the
        model makes it climb to another scale. V3d_View has no "hide" for it, so
        the same trihedron is put back with nothing left to draw. Used to hold it
        still while the transform dialog previews, and to let it settle again on
        the placement that is kept (see MainWindow._slot_edit_transform).
        """
        self._trihedron_visible = visible
        if self._trihedron is None or not self._ensure_display_valid():
            return
        try:
            self._trihedron.SetDrawAxes(visible)
            self._trihedron.SetDrawGrid(visible)
            self.View.GraduatedTrihedronDisplay(self._trihedron)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] set_trihedron_visible error: {e}", flush=True)

    def set_view_mode(self, mode: int):
        if not self._ensure_display_valid():
            return
        try:
            self._current_mode = mode
            self.Context.SetDisplayMode(mode, True)
            self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    # ---- Display switches (the view bar under the viewport) ----

    def _model_shapes(self) -> list:
        """The AIS_Shape objects on screen, without the axis furniture."""
        return [ais for ais in self._displayed_shapes.values()
                if isinstance(ais, AIS_Shape)]

    def set_edges_visible(self, visible: bool):
        """Draw or hide the face boundaries of every part.

        AIS_Shaded leaves them off, so the toggle has to bring its own aspect:
        the shape's own colour would draw the boundary invisibly on the face of
        the same colour.
        """
        if not self._ensure_display_valid():
            return
        try:
            for ais in self._model_shapes():
                drawer = ais.Attributes()
                drawer.SetFaceBoundaryDraw(visible)
                if visible:
                    drawer.SetupOwnFaceBoundaryAspect()
                    drawer.FaceBoundaryAspect().SetColor(EDGE_COLOR)
                self.Context.Redisplay(ais, False)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] set_edges_visible error: {e}", flush=True)

    def set_transparency(self, value: float):
        """Set the transparency of every part at once."""
        if not self._ensure_display_valid():
            return
        try:
            for ais in self._model_shapes():
                ais.SetTransparency(value)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] set_transparency error: {e}", flush=True)

    def set_explode_offset(self, ais_shape: AIS_Shape, offset):
        """Draw one part shifted by `offset`, or in place when it is None.

        This is a local transformation on the presentation, not a change to the
        shape: `ais_shape.Shape()` stays the real geometry, which is what the
        bounding box panel, the interference check and the export read.
        """
        if ais_shape is None:
            return
        if not self._ensure_display_valid():
            return
        try:
            trsf = gp_Trsf()
            if offset is not None:
                trsf.SetTranslation(gp_Vec(offset[0], offset[1], offset[2]))
            ais_shape.SetLocalTransformation(trsf)
        except Exception as e:
            print(f"[OCC] set_explode_offset error: {e}", flush=True)

    def set_view_preset(self, axis: str):
        """Look along -X, -Y or -Z, keeping Z up, then fit the model."""
        preset = VIEW_PRESETS.get(axis)
        if preset is None or not self._ensure_display_valid():
            return
        try:
            self.View.SetProj(preset)
            self._display.FitAll()
        except Exception as e:
            print(f"[OCC] set_view_preset error: {e}", flush=True)

    def set_perspective(self, enabled: bool):
        if not self._ensure_display_valid():
            return
        try:
            camera = self.View.Camera()
            camera.SetProjectionType(
                Graphic3d_Camera.Projection_Perspective if enabled
                else Graphic3d_Camera.Projection_Orthographic)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] set_perspective error: {e}", flush=True)

    def _model_bounds(self):
        """Bounding box around every part on screen, or None when there is none."""
        boxes = [box for box in
                 (self.compute_shape_bounding_box(ais)
                  for ais in self._model_shapes())
                 if box is not None]
        if not boxes:
            return None
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                min(b[2] for b in boxes), max(b[3] for b in boxes),
                max(b[4] for b in boxes), max(b[5] for b in boxes))

    def _clip_plane_object(self):
        """The cutting plane, created on first use and then only ever moved."""
        if self._clip_plane is None:
            plane = Graphic3d_ClipPlane(
                gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, -1.0)))
            # Without capping the cut shows the inside of the shell, which reads
            # as a modelling error rather than as a section.
            plane.SetCapping(True)
            plane.SetCappingColor(CLIP_CAP_COLOR)
            self.View.AddClipPlane(plane)
            self._clip_plane = plane
        return self._clip_plane

    def set_clip(self, height: Optional[float], axis: str = "Z"):
        """Cut the model open with a plane perpendicular to `axis`.

        `height` is a percentage of the model's extent along `axis`, measured
        from its low end: 100 leaves all of it, 0 cuts it away entirely, None
        switches the cut off. The plane belongs to the view, not to the shapes,
        so the export, the mesh and the interference check still see whole parts.
        """
        if not self._ensure_display_valid():
            return
        try:
            plane = self._clip_plane_object()
            if height is None:
                plane.SetOn(False)
            else:
                bounds = self._model_bounds()
                if bounds is None:
                    plane.SetOn(False)
                    self.Context.UpdateCurrentViewer()
                    return
                index, normal = CLIP_AXES.get(axis, CLIP_AXES["Z"])
                low, high = bounds[index], bounds[index + 3]
                fraction = max(0.0, min(100.0, height)) / 100.0
                point = [0.0, 0.0, 0.0]
                point[index] = low + (high - low) * fraction
                plane.SetEquation(gp_Pln(gp_Pnt(*point), normal))
                plane.SetOn(True)
            self.Context.UpdateCurrentViewer()
        except Exception as e:
            print(f"[OCC] set_clip error: {e}", flush=True)

    def highlight_shape(self, ais_shape: AIS_Shape):
        """Paint one shape in HIGHLIGHT_COLOR, remembering the look it had.

        The colour is set on the shape itself instead of going through OCCT's
        selection: on this build a selected object is only redrawn with its
        edges recoloured, which is impossible to spot on a shaded part -- and
        the parts here are half transparent on top of that.
        """
        if ais_shape is None or not self._ensure_display_valid():
            return
        self.clear_highlight()
        try:
            # AIS_Shape.Color() only answers through an output parameter.
            was = Quantity_Color()
            ais_shape.Color(was)
            self._highlight_backup = (ais_shape, was, ais_shape.Transparency())
            ais_shape.SetColor(HIGHLIGHT_COLOR)
            ais_shape.SetTransparency(HIGHLIGHT_TRANSPARENCY)
            self.Context.UpdateCurrentViewer()
        except Exception:
            self.clear_highlight()

    def toggle_highlight(self, ais_shape: AIS_Shape):
        """Highlight this shape, or drop the highlight if it is already lit.

        A tree click emits a selection for *every* click, including the one the
        user means as "deselect". Without this the second click re-painted the
        same yellow with transparency 0, so the part stayed opaque until the
        model was imported again -- the backup existed but nothing consumed it.
        """
        if (self._highlight_backup is not None
                and self._highlight_backup[0] is ais_shape):
            self.clear_highlight()
            return
        self.highlight_shape(ais_shape)

    def clear_highlight(self):
        """Put the highlighted shape back to the look it had."""
        backup, self._highlight_backup = self._highlight_backup, None
        if backup is None:
            return
        try:
            ais_shape, color, transparency = backup
            ais_shape.SetColor(color)
            ais_shape.SetTransparency(transparency)
            self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    def clear_selection(self):
        self.clear_highlight()
        if not self._ensure_display_valid():
            return
        try:
            self.Context.ClearSelected(True)
            self.Context.UpdateCurrentViewer()
        except Exception:
            pass

    # ---- Mouse events ----

    def _device_scale(self) -> float:
        """Device pixels of OCCT's window per logical pixel of this widget."""
        try:
            size = self.View.Window().Size()
            if self.width() > 0 and size[0] > 0:
                return size[0] / float(self.width())
        except Exception:
            pass
        return self.devicePixelRatioF() or 1.0

    def _device_point(self, pos) -> Tuple[int, int]:
        """Position in the pixels OCCT's window counts in.

        Qt reports positions in logical pixels, the native window OCCT draws
        into is in device pixels. On a scaled display (1.5 here) the two differ
        by that ratio, so picking, panning and rotation with raw Qt coordinates
        all land or move somewhere other than where the cursor is.
        """
        scale = self._device_scale()
        return int(pos.x() * scale), int(pos.y() * scale)

    def mousePressEvent(self, event):
        if not self._ensure_display_valid():
            return
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                self._last_mouse_pos = event.position().toPoint()
                self._press_pos = self._last_mouse_pos
                self._view_operation = 0
            elif event.button() == Qt.MouseButton.MiddleButton:
                self._last_mouse_pos = event.position().toPoint()
                self._view_operation = 1
        except Exception:
            pass

    def mouseReleaseEvent(self, event):
        if not self._ensure_display_valid():
            return
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                if self._view_operation == 0:
                    rx, ry = self._device_point(event.position())
                    # SelectPoint detects and selects in one call, with the
                    # scheme saying what a click means: Replace, so the part
                    # clicked is the only one selected. It also needs no
                    # MoveTo first, which is what the old code was built on.
                    status = self.Context.SelectPoint(
                        Graphic3d_Vec2i(rx, ry), self.View,
                        AIS_SelectionScheme_Replace)
                    self.Context.InitSelected()
                    if (status != AIS_SOP_NothingSelected
                            and self.Context.MoreSelected()):
                        # The pick hands back everything along the ray, nearest
                        # first; keep only that one, or OCCT paints its own
                        # selection colour on the parts hidden behind it.
                        target = self.Context.SelectedInteractive()
                        self.Context.ClearSelected(False)
                        self.Context.SetSelected(target, True)
                        self.sig_shape_selected.emit(target)
                    else:
                        # Empty space: the way to deselect is to click off the
                        # model, so the listeners get told there is nothing.
                        self.sig_shape_selected.emit(None)
                    self.Context.UpdateCurrentViewer()
                self._view_operation = 0
                self._press_pos = None
            elif event.button() == Qt.MouseButton.MiddleButton:
                self._view_operation = 0
        except Exception:
            pass

    def mouseMoveEvent(self, event):
        if not self._ensure_display_valid() or self._last_mouse_pos is None:
            return
        try:
            rx, ry = self._device_point(event.position())

            buttons = event.buttons()
            if buttons & Qt.MouseButton.LeftButton:
                if self._view_operation == 0:
                    # A press that has not travelled yet is a click in
                    # progress, not a rotation: rotating here would make the
                    # release skip the pick below.
                    if (self._press_pos is None
                            or (event.position().toPoint()
                                - self._press_pos).manhattanLength()
                            <= CLICK_TOLERANCE):
                        self._last_mouse_pos = event.position().toPoint()
                        return
                    # Pivot at the press, not at the position the drag has
                    # already reached: OCCT measures the rotation from the
                    # point it is given here, so passing the current one threw
                    # the first move of every drag away.
                    self.View.StartRotation(
                        *self._device_point(self._press_pos))
                    self._view_operation = 3
                self.View.Rotation(rx, ry)
            elif buttons & Qt.MouseButton.MiddleButton:
                # Pan is in window pixels too, so the drag has to be measured
                # in them as well or the model lags behind the cursor.
                last_x, last_y = self._device_point(self._last_mouse_pos)
                self.View.Pan(rx - last_x, last_y - ry)
            self._last_mouse_pos = event.position().toPoint()
        except Exception:
            pass

    def wheelEvent(self, event):
        if not self._ensure_display_valid():
            return
        try:
            delta = event.angleDelta().y()
            if delta > 0:
                self.View.SetZoom(1.1)
            else:
                self.View.SetZoom(0.9)
        except Exception:
            pass

    # ---- Bounding box computation ----

    def compute_shape_bounding_box(self, ais_shape: AIS_Shape) -> Optional[Tuple[float, float, float, float, float, float]]:
        """Compute axis-aligned bounding box of an AIS shape.

        Returns (x_min, y_min, z_min, x_max, y_max, z_max) or None on failure.
        """
        if ais_shape is None:
            return None
        try:
            shape = ais_shape.Shape()
            if shape is None or shape.IsNull():
                return None
            from OCC.Core.Bnd import Bnd_Box
            from OCC.Core.BRepBndLib import brepbndlib
            bbox = Bnd_Box()
            brepbndlib.Add(shape, bbox)
            return bbox.Get()
        except Exception as e:
            print(f"[OCC] compute_shape_bounding_box error: {e}", flush=True)
            return None
