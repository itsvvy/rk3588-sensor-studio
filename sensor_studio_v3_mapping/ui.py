from __future__ import annotations

import logging
import signal
import threading
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from sensor_studio_v3_trailtest.controller import RecordingController, StudioState
from sensor_studio_v3_trailtest.ui import StudioWindow

from .mapping import MappingSnapshot, MappingWorker


log = logging.getLogger(__name__)


class MappingStudioWindow(StudioWindow):
    """Keep the accepted DVS window and open an independent mapping window."""

    MAP_WIDTH = 1080
    MAP_HEIGHT = 640

    def __init__(
        self,
        controller: RecordingController,
        sources: list[Any],
        mapper: MappingWorker,
    ) -> None:
        super().__init__(controller, sources)
        self.mapper = mapper

    def _render_mapping_canvas(self, snapshot: MappingSnapshot) -> np.ndarray:
        canvas = Image.new("RGB", (self.MAP_WIDTH, self.MAP_HEIGHT), "#05070d")
        draw = ImageDraw.Draw(canvas)
        result = snapshot.result
        direction = self.mapper.direction
        direction_title = (
            "CIS -> DVS"
            if direction == "cis-to-dvs"
            else "DVS -> CIS left"
        )
        draw.rectangle((0, 0, self.MAP_WIDTH, 42), fill="#0b1220")
        draw.text(
            (16, 11),
            f"MAPPING MONITOR  ·  {direction_title}",
            fill="#e5e7eb",
            font=self._pillow_font,
        )
        if snapshot.error:
            status = "ERROR"
            status_color = "#ef4444"
        elif result is None:
            status = "WAITING FOR CIS FRAME"
            status_color = "#f59e0b"
        else:
            status = (
                f"{result.stats.get('processing_fps', 0.0):.1f} Hz   "
                f"{result.stats.get('processing_ms', 0.0):.0f} ms/frame"
            )
            status_color = "#22c55e"
        draw.text(
            (self.MAP_WIDTH - 330, 11),
            status,
            fill=status_color,
            font=self._pillow_font,
        )

        if direction == "cis-to-dvs":
            titles = ("CIS -> DVS MASTER", "CIS -> DVS SLAVE")
        else:
            titles = ("DVS MASTER -> CIS LEFT", "DVS SLAVE -> CIS LEFT")
        boxes = ((16, 48, 532, 408), (548, 48, 1064, 408))
        for index, (box, title) in enumerate(zip(boxes, titles)):
            draw.rounded_rectangle(
                box,
                radius=8,
                fill="#0d1320",
                outline="#334155",
                width=2,
            )
            draw.text(
                (box[0] + 14, box[1] + 10),
                title,
                fill="#e5e7eb",
                font=self._pillow_font,
            )
            if result is None:
                self._draw_message(
                    draw,
                    snapshot.error or "Waiting for a synchronized CIS frame...",
                    box,
                    "#f59e0b" if not snapshot.error else "#ef4444",
                )
            else:
                self._fit_image(canvas, result.panels[index], box)

        depth_box = (16, 420, 532, 624)
        draw.rounded_rectangle(
            depth_box,
            radius=8,
            fill="#0d1320",
            outline="#334155",
            width=2,
        )
        draw.text(
            (depth_box[0] + 14, depth_box[1] + 10),
            "CIS STEREO DEPTH  ·  diagnostic only",
            fill="#e5e7eb",
            font=self._pillow_font,
        )
        stats_box = (548, 420, 1064, 624)
        draw.rounded_rectangle(
            stats_box,
            radius=8,
            fill="#0d1320",
            outline="#334155",
            width=2,
        )
        draw.text(
            (stats_box[0] + 14, stats_box[1] + 10),
            "DEPTH / MAPPING COVERAGE",
            fill="#e5e7eb",
            font=self._pillow_font,
        )
        if result is not None:
            self._fit_image(canvas, result.depth_preview, depth_box)
            stats = result.stats
            median = stats.get("depth_median_m")
            median_text = "--" if median is None else f"{median:.3f} m"
            lines = [
                f"depth valid: {stats.get('depth_valid_percent', 0):.1f}%   median {median_text}",
                f"DVS master coverage: {stats.get('dvs_master_coverage_percent', 0):.1f}%",
                f"DVS slave coverage:  {stats.get('dvs_slave_coverage_percent', 0):.1f}%",
                f"rectified grid: {stats.get('rectified_size', ['--', '--'])[0]}×{stats.get('rectified_size', ['--', '--'])[1]}"
                f"   disparities: {stats.get('num_disparities', '--')}",
            ]
            if direction == "cis-to-dvs":
                lines.append(
                    f"events: master {stats.get('master_positive_pixels', 0) + stats.get('master_negative_pixels', 0)}"
                    f" / slave {stats.get('slave_positive_pixels', 0) + stats.get('slave_negative_pixels', 0)}"
                )
                lines.append("blue = ON   red = OFF   gray = CIS projected to DVS")
            else:
                lines.append(
                    f"mapped events: master {stats.get('master_events_mapped', 0)}"
                    f" / {stats.get('master_events_total', 0)}, "
                    f"slave {stats.get('slave_events_mapped', 0)}"
                    f" / {stats.get('slave_events_total', 0)}"
                )
                lines.append("blue = ON   red = OFF   gray = CIS left original")
            for row, text in enumerate(lines):
                draw.text(
                    (stats_box[0] + 16, stats_box[1] + 42 + row * 24),
                    text,
                    fill="#cbd5e1",
                    font=self._small_font,
                )
        elif snapshot.error:
            self._draw_message(draw, snapshot.error, stats_box, "#ef4444")
        rgb = np.asarray(canvas, dtype=np.uint8)
        return np.ascontiguousarray(rgb[:, :, ::-1])

    def run(self) -> None:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

        main_window = None
        mapping_window = None
        previous_handlers = {}

        def pixbuf_from_bgr(frame: np.ndarray, width: int, height: int):
            bgr = np.ascontiguousarray(frame[:, :, ::-1])
            data = GLib.Bytes.new(bgr.tobytes())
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

            mapping_window = Gtk.Window(title="DVS ↔ CIS Mapping Monitor")
            mapping_window.set_default_size(self.MAP_WIDTH, self.MAP_HEIGHT)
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

            def update_frame():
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
                    mapping_image.set_from_pixbuf(
                        pixbuf_from_bgr(
                            self._render_mapping_canvas(self.mapper.latest()),
                            self.MAP_WIDTH,
                            self.MAP_HEIGHT,
                        )
                    )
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
