from __future__ import annotations

import logging
import signal
from typing import Any

import numpy as np

from sensor_studio_v3_trailtest.controller import RecordingController, StudioState
from sensor_studio_v3_trailtest.ui import StudioWindow

from .mapping import MappingSnapshot, MappingWorker


log = logging.getLogger(__name__)


class MappingStudioWindow(StudioWindow):
    """Accepted v3 window plus a frameless-content mapping image window."""

    # Display-only zoom. Mapping itself remains on the native 320x320 grids.
    MAPPING_DISPLAY_SCALE = 1.5

    def __init__(
        self,
        controller: RecordingController,
        sources: list[Any],
        mapper: MappingWorker,
    ) -> None:
        super().__init__(controller, sources)
        self.mapper = mapper

    def _mapping_canvas_size(self) -> tuple[int, int]:
        # Two native target views concatenated directly, without borders,
        # labels, statistics, or a depth thumbnail.
        if self.mapper.direction == "cis-to-dvs":
            base_width, base_height = 640, 320
        else:
            base_width, base_height = 1280, 360
        return (
            int(round(base_width * self.MAPPING_DISPLAY_SCALE)),
            int(round(base_height * self.MAPPING_DISPLAY_SCALE)),
        )

    def _render_mapping_canvas(self, snapshot: MappingSnapshot) -> np.ndarray:
        width, height = self._mapping_canvas_size()
        if snapshot.result is None:
            return np.zeros((height, width, 3), dtype=np.uint8)
        # Panels already share the target grid: 320x320 DVS master/slave for
        # CIS->DVS, or 640x360 projections into the same CIS left view for
        # DVS->CIS. No artificial aspect-ratio resize is applied here.
        picture = np.ascontiguousarray(
            np.concatenate(snapshot.result.panels, axis=1)
        )
        if self.MAPPING_DISPLAY_SCALE == 1.0:
            return picture
        import cv2

        return cv2.resize(
            picture,
            self._mapping_canvas_size(),
            interpolation=cv2.INTER_CUBIC,
        )

    def run(self) -> None:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

        main_window = None
        mapping_window = None
        previous_handlers = {}
        map_width, map_height = self._mapping_canvas_size()

        def pixbuf_from_bgr(frame: np.ndarray, width: int, height: int):
            rgb = np.ascontiguousarray(frame[:, :, ::-1])
            data = GLib.Bytes.new(rgb.tobytes())
            return GdkPixbuf.Pixbuf.new_from_bytes(
                data,
                GdkPixbuf.Colorspace.RGB,
                False,
                8,
                width,
                height,
                width * 3,
            )

        try:
            main_window = Gtk.Window(title="DVS - Sensor Studio v3 mapping")
            main_window.set_default_size(self.WIDTH, self.HEIGHT)
            main_window.set_resizable(False)
            main_image = Gtk.Image()
            main_window.set_child(main_image)

            mapping_window = Gtk.Window(title="DVS Mapping Monitor")
            mapping_window.set_default_size(map_width, map_height)
            mapping_window.set_resizable(False)
            mapping_image = Gtk.Image()
            mapping_window.set_child(mapping_image)

            def on_key(_controller, keyval, _keycode, _state):
                if keyval == Gdk.KEY_space:
                    self.controller.start_recording()
                    return True
                if keyval in {Gdk.KEY_q, Gdk.KEY_Q, Gdk.KEY_Escape}:
                    self._exit_requested.set()
                    return True
                return False

            def on_delete(*_args):
                self._exit_requested.set()
                return True

            for window in (main_window, mapping_window):
                key_controller = Gtk.EventControllerKey.new()
                key_controller.connect("key-pressed", on_key)
                window.add_controller(key_controller)
                window.connect("close-request", on_delete)
            main_window.present()
            mapping_window.present()

            def request_exit_signal(_signum, _frame):
                self._exit_requested.set()

            for signum in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[signum] = signal.signal(
                    signum, request_exit_signal
                )
            loop = GLib.MainLoop()
            last_mapping_sequence = -1
            last_mapping_error = None

            def update_frame():
                nonlocal last_mapping_sequence, last_mapping_error
                if self._exit_requested.is_set():
                    loop.quit()
                    return False
                try:
                    self.controller.tick()
                    main_image.set_from_pixbuf(
                        pixbuf_from_bgr(
                            self._render_canvas(),
                            self.WIDTH,
                            self.HEIGHT,
                        )
                    )
                    mapping_snapshot = self.mapper.latest()
                    if (
                        mapping_snapshot.sequence != last_mapping_sequence
                        or mapping_snapshot.error != last_mapping_error
                    ):
                        mapping_image.set_from_pixbuf(
                            pixbuf_from_bgr(
                                self._render_mapping_canvas(mapping_snapshot),
                                map_width,
                                map_height,
                            )
                        )
                        last_mapping_sequence = mapping_snapshot.sequence
                        last_mapping_error = mapping_snapshot.error
                except Exception:
                    log.exception("Rendering v3 mapping window failed")
                return True

            GLib.timeout_add(33, update_frame)
            loop.run()
        except KeyboardInterrupt:
            log.info("Interrupted from keyboard")
        finally:
            self.controller.request_exit()
            for window in (mapping_window, main_window):
                if window is not None:
                    try:
                        window.destroy()
                    except Exception:
                        log.exception("Destroying mapping window failed")
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)
            self._window = None
