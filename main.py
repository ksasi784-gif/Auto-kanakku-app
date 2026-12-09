import os
import json
import math
import time
import random
import datetime
import urllib.parse
import urllib.request
import webbrowser
import qrcode
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.image import Image
from kivy.uix.popup import Popup
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.utils import platform
from kivy.graphics import Color, RoundedRectangle

Window.clearcolor = (1, 1, 1, 1)

STATE_FILE = "meter_state.json"
CTRL_FILE = "meter_ctrl.json"
LIVE_GPS_FILE = "gps_live.json"
HISTORY_FILE = "bill_history.json"

if platform == 'android':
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


class TaxiMeterApp(App):
    def build(self):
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

        main_layout = BoxLayout(orientation='vertical', padding=10, spacing=8)

        # Header Banner
        header_banner = BoxLayout(
            orientation='horizontal',
            size_hint=(1, 0.14),
            padding=[10, 6, 10, 6],
            spacing=10
        )

        with header_banner.canvas.before:
            Color(0.1, 0.1, 0.1, 1)
            self.banner_border = RoundedRectangle(pos=header_banner.pos, size=header_banner.size, radius=[14])
            Color(1.0, 0.78, 0.05, 1)
            self.banner_bg = RoundedRectangle(
                pos=(header_banner.x + 2, header_banner.y + 2),
                size=(header_banner.width - 4, header_banner.height - 4),
                radius=[12]
            )

        def update_banner_rect(instance, value):
            self.banner_border.pos = instance.pos
            self.banner_border.size = instance.size
            self.banner_bg.pos = (instance.x + 2.5, instance.y + 2.5)
            self.banner_bg.size = (instance.width - 5, instance.height - 5)

        header_banner.bind(pos=update_banner_rect, size=update_banner_rect)

        if os.path.exists("icon.png"):
            logo_img = Image(source="icon.png", size_hint=(0.2, 1))
            header_banner.add_widget(logo_img)

        title_col = BoxLayout(orientation='vertical', spacing=2)
        title_col.add_widget(Label(
            text="TAMILAN AUTO METER",
            font_size='19sp',
            bold=True,
            color=(0.08, 0.08, 0.08, 1)
        ))
        self.clock_display = Label(
            text=datetime.datetime.now().strftime("%d-%m-%Y | %I:%M:%S %p"),
            font_size='12sp',
            bold=True,
            color=(0.2, 0.2, 0.2, 1)
        )
        title_col.add_widget(self.clock_display)

        self.gps_status_label = Label(
            text="GPS: Ready (Press START)",
            font_size='11sp',
            bold=True,
            color=(0.0, 0.45, 0.1, 1)
        )
        title_col.add_widget(self.gps_status_label)
        header_banner.add_widget(title_col)

        main_layout.add_widget(header_banner)

        # Rate Controls
        settings_grid = GridLayout(cols=4, size_hint=(1, 0.14), spacing=4)
        minus_col = (0.85, 0.25, 0.2, 1)
        plus_col = (0.15, 0.55, 0.85, 1)

        # 1. Base Fare
        b_box = BoxLayout(orientation='vertical')
        b_box.add_widget(Label(text="BASE RS", font_size='10sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        b_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        b_m = Button(text="-", font_size='16sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        b_m.bind(on_press=lambda x: self.adjust_rate('base', -5))
        self.b_btn = Button(text=str(int(self.val_base)), font_size='15sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.9, 0.9, 0.9, 1), color=(0.1, 0.1, 0.1, 1))
        self.b_btn.bind(on_press=lambda x: self.open_keypad('base'))
        b_p = Button(text="+", font_size='16sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        b_p.bind(on_press=lambda x: self.adjust_rate('base', 5))
        b_ctrl.add_widget(b_m)
        b_ctrl.add_widget(self.b_btn)
        b_ctrl.add_widget(b_p)
        b_box.add_widget(b_ctrl)

        # 2. Minimum KM
        mkm_box = BoxLayout(orientation='vertical')
        mkm_box.add_widget(Label(text="MIN KM", font_size='10sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        mkm_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        mkm_m = Button(text="-", font_size='16sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        mkm_m.bind(on_press=lambda x: self.adjust_rate('min_km', -0.5))
        self.mkm_btn = Button(text=f"{self.base_km_limit:.1f}", font_size='15sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.9, 0.9, 0.9, 1), color=(0.1, 0.1, 0.1, 1))
        self.mkm_btn.bind(on_press=lambda x: self.open_keypad('min_km'))
        mkm_p = Button(text="+", font_size='16sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        mkm_p.bind(on_press=lambda x: self.adjust_rate('min_km', 0.5))
        mkm_ctrl.add_widget(mkm_m)
        mkm_ctrl.add_widget(self.mkm_btn)
        mkm_ctrl.add_widget(mkm_p)
        mkm_box.add_widget(mkm_ctrl)

        # 3. Per KM
        km_box = BoxLayout(orientation='vertical')
        km_box.add_widget(Label(text="PER KM", font_size='10sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        km_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        km_m = Button(text="-", font_size='16sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        km_m.bind(
