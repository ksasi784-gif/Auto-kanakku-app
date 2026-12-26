import os
import json
import math
import time
import random
import datetime
import traceback
import urllib.parse
import urllib.request
import webbrowser
import qrcode
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.image import Image
from kivy.uix.popup import Popup
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.utils import platform
from kivy.graphics import Color, RoundedRectangle

Window.clearcolor = (0.94, 0.96, 0.95, 1)

STATE_FILE = "meter_state.json"
CTRL_FILE = "meter_ctrl.json"
LIVE_GPS_FILE = "gps_live.json"
HISTORY_FILE = "bill_history.json"

if platform == 'android':
    try:
        from jnius import autoclass, cast
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        Context = autoclass('android.content.Context')
        PowerManager = autoclass('android.os.PowerManager')
        ToneGenerator = autoclass('android.media.ToneGenerator')
        AudioManager = autoclass('android.media.AudioManager')
        Intent = autoclass('android.content.Intent')
        File = autoclass('java.io.File')
        StrictMode = autoclass('android.os.StrictMode')
        VmPolicyBuilder = autoclass('android.os.StrictMode$VmPolicy$Builder')
        Uri = autoclass('android.net.Uri')
        JString = autoclass('java.lang.String')
    except Exception:
        pass


def save_json_atomic(filepath, data):
    tmp = filepath + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, filepath)
    except Exception:
        pass


def load_json(filepath, default):
    if os.path.exists(filepath):
        try:
            with open(filepath, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def resolve_address(lat, lon):
    if lat is None or lon is None:
        return "Madurai, Tamil Nadu, India"
    try:
        url = f"https://nominatim.openstreetmap.org/reverse?format=json&lat={lat:.6f}&lon={lon:.6f}"
        req = urllib.request.Request(url, headers={"User-Agent": "TamilanAutoMeter/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data and "display_name" in data:
                return data["display_name"]
    except Exception:
        pass
    return f"GPS: {lat:.5f}, {lon:.5f} (Madurai)"


def add_rounded_bg(widget, rgba, radius=14, border_rgba=None, border_width=1.5):
    try:
        with widget.canvas.before:
            if border_rgba:
                Color(*border_rgba)
                border = RoundedRectangle(pos=widget.pos, size=widget.size, radius=[radius])
                Color(*rgba)
                rect = RoundedRectangle(
                    pos=(widget.x + border_width, widget.y + border_width),
                    size=(max(0, widget.width - border_width * 2), max(0, widget.height - border_width * 2)),
                    radius=[max(0, radius - 1)]
                )
            else:
                border = None
                Color(*rgba)
                rect = RoundedRectangle(pos=widget.pos, size=widget.size, radius=[radius])

        def update_bg(inst, val):
            try:
                if border is not None:
                    border.pos = inst.pos
                    border.size = inst.size
                    rect.pos = (inst.x + border_width, inst.y + border_width)
                    rect.size = (max(0, inst.width - border_width * 2), max(0, inst.height - border_width * 2))
                else:
                    rect.pos = inst.pos
                    rect.size = inst.size
            except Exception:
                pass

        widget.bind(pos=update_bg, size=update_bg)
    except Exception:
        pass


class TaxiMeterApp(App):
    def build(self):
        try:
            return self._build_safe()
        except Exception as e:
            err_msg = f"Startup Error:\n{str(e)}\n\n{traceback.format_exc()}"
            box = BoxLayout(orientation='vertical', padding=16, spacing=10)
            box.add_widget(Label(
                text=err_msg[:900],
                font_size='12sp',
                color=(0.8, 0.1, 0.1, 1)
            ))
            return box

    def _build_safe(self):
        self.is_running = False
        self.is_waiting = False

        self.trip_id = str(random.randint(100000, 999999))
        self.trip_start_ts = None
        self.pickup_time_str = ""
        self.dropoff_time_str = ""
        self.start_lat = None
        self.start_lon = None
        self.curr_lat = None
        self.curr_lon = None
        self.payment_mode = "Cash"

        self.accumulated_wait_sec = 0.0
        self.wait_start_ts = None
        self.last_gps_move_ts = None

        self.trip_seconds = 0
        self.wait_seconds = 0
        self.distance_km = 0.0

        self.wake_lock = None
        self.tone_gen = None

        self.val_base = 70.0
        self.base_km_limit = 1.5
        self.val_km = 25.0
        self.val_wait = 1.8
        self.total_fare = self.val_base
        self.upi_id = "9698421798@kotak811"

        if platform == 'android':
            try:
                self.tone_gen = ToneGenerator(AudioManager.STREAM_MUSIC, 85)
                builder = VmPolicyBuilder()
                StrictMode.setVmPolicy(builder.build())
            except Exception:
                pass

        root = BoxLayout(orientation='vertical')

        # 1. Dark Green Top Header Bar
        header_bar = BoxLayout(
            orientation='horizontal',
            size_hint=(1, None),
            height=62,
            padding=[12, 8, 12, 8],
            spacing=8
        )
        add_rounded_bg(header_bar, (0.08, 0.33, 0.18, 1), radius=0)

        if os.path.exists("icon.png"):
            logo_img = Image(source="icon.png", size_hint=(None, 1), width=42)
            header_bar.add_widget(logo_img)

        title_col = BoxLayout(orientation='vertical', spacing=1)
        title_col.add_widget(Label(
            text="Meter Only",
            font_size='19sp',
            bold=True,
            color=(1, 1, 1, 1),
            halign='left',
            valign='middle'
        ))
        self.clock_display = Label(
            text=datetime.datetime.now().strftime("%d-%m-%Y | %I:%M:%S %p"),
            font_size='10sp',
            color=(0.82, 0.94, 0.85, 1),
            halign='left'
        )
        title_col.add_widget(self.clock_display)
        header_bar.add_widget(title_col)

        is_night = (datetime.datetime.now().hour >= 22 or datetime.datetime.now().hour < 5)
        self.shift_badge = Label(
            text="NIGHT" if is_night else "MORNING",
            font_size='11sp',
            bold=True,
            color=(1, 1, 1, 1),
            size_hint=(None, 0.72),
            width=84,
            pos_hint={'center_y': 0.5}
        )
        add_rounded_bg(self.shift_badge, (0.12, 0.42, 0.24, 1), radius=10, border_rgba=(0.55, 0.85, 0.65, 1), border_width=1)
        header_bar.add_widget(self.shift_badge)

        root.add_widget(header_bar)

        # Scrollable Main Body
        scroll = ScrollView(size_hint=(1, 1))
        main_layout = BoxLayout(
            orientation='vertical',
            padding=[12, 10, 12, 14],
            spacing=10,
            size_hint_y=None
        )
        main_layout.bind(minimum_height=main_layout.setter('height'))

        # 2. Big Green TOTAL FARE Card
        fare_card = BoxLayout(
            orientation='vertical',
            size_hint=(1, None),
            height=155,
            padding=[16, 12, 16, 12],
            spacing=4
        )
        add_rounded_bg(fare_card, (0.11, 0.45, 0.20, 1), radius=18)

        fare_top_row = BoxLayout(orientation='horizontal', size_hint=(1, 0.24))
        fare_top_row.add_widget(Label(
            text="TOTAL FARE",
            
