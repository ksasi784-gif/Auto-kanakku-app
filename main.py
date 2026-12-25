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
    ContentValues = autoclass('android.content.ContentValues')
    MediaStoreDownloads = autoclass('android.provider.MediaStore$Downloads')
    MediaStoreMediaColumns = autoclass('android.provider.MediaStore$MediaColumns')
    Environment = autoclass('android.os.Environment')
    JString = autoclass('java.lang.String')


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
            def update_bg(inst, val):
                border.pos = inst.pos
                border.size = inst.size
                rect.pos = (inst.x + border_width, inst.y + border_width)
                rect.size = (max(0, inst.width - border_width * 2), max(0, inst.height - border_width * 2))
        else:
            Color(*rgba)
            rect = RoundedRectangle(pos=widget.pos, size=widget.size, radius=[radius])
            def update_bg(inst, val):
                rect.pos = inst.pos
                rect.size = inst.size
    widget.bind(pos=update_bg, size=update_bg)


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
            font_size='13sp',
            bold=True,
            color=(0.86, 0.96, 0.88, 1),
            halign='left',
            text_size=(180, None)
        ))
        self.timer_pill = Label(
            text="00:00:00",
            font_size='13sp',
            bold=True,
            color=(1, 1, 1, 1),
            size_hint=(None, 1),
            width=95
        )
        add_rounded_bg(self.timer_pill, (0.20, 0.56, 0.29, 1), radius=12)
        fare_top_row.add_widget(self.timer_pill)
        fare_card.add_widget(fare_top_row)

        self.fare_display = Label(
            text=f"Rs. {self.total_fare:.2f}",
            font_size='46sp',
            bold=True,
            color=(1, 1, 1, 1),
            size_hint=(1, 0.56)
        )
        fare_card.add_widget(self.fare_display)

        self.gps_status_label = Label(
            text="Ready (Press START METER)",
            font_size='12sp',
            bold=True,
            color=(0.90, 0.98, 0.90, 1),
            size_hint=(1, 0.20)
        )
        fare_card.add_widget(self.gps_status_label)
        main_layout.add_widget(fare_card)

        # 3. White Fare Breakdown Card
        bd_card = BoxLayout(
            orientation='vertical',
            size_hint=(1, None),
            height=158,
            padding=[14, 10, 14, 10],
            spacing=5
        )
        add_rounded_bg(bd_card, (1, 1, 1, 1), radius=16, border_rgba=(0.85, 0.88, 0.86, 1), border_width=1)

        bd_card.add_widget(Label(
            text="Fare Breakdown",
            font_size='14sp',
            bold=True,
            color=(0.10, 0.30, 0.16, 1),
            halign='left',
            text_size=(320, None),
            size_hint=(1, 0.22)
        ))

        def make_bd_row(left_text, right_text, bold=False, color=(0.15, 0.15, 0.15, 1)):
            r = BoxLayout(orientation='horizontal', size_hint=(1, 0.19))
            l_lbl = Label(text=left_text, font_size='12sp', bold=bold, color=color, halign='left', text_size=(210, None))
            r_lbl = Label(text=right_text, font_size='13sp', bold=True, color=color, halign='right', text_size=(100, None))
            r.add_widget(l_lbl)
            r.add_widget(r_lbl)
            return r, l_lbl, r_lbl

        r1, self.bd_base_l, self.bd_base_r = make_bd_row(f"Base Fare ({self.base_km_limit:.1f} km)", f"Rs. {self.val_base:.2f}")
        r2, self.bd_dist_l, self.bd_dist_r = make_bd_row("Distance Fare (0.00 km)", "Rs. 0.00")
        r3, self.bd_wait_l, self.bd_wait_r = make_bd_row("Waiting Fare (0.0 min)", "Rs. 0.00")
        r4, self.bd_tot_l, self.bd_tot_r = make_bd_row("Total", f"Rs. {self.total_fare:.2f}", bold=True, color=(0.08, 0.38, 0.18, 1))

        bd_card.add_widget(r1)
        bd_card.add_widget(r2)
        bd_card.add_widget(r3)
        bd_card.add_widget(r4)
        main_layout.add_widget(bd_card)

        # 4. Control Buttons (Orange WAIT + Big Red/Green START/STOP)
        ctrl_row = BoxLayout(
            orientation='horizontal',
            size_hint=(1, None),
            height=58,
            spacing=10
        )

        self.wait_btn = Button(
            text="||  WAIT",
            font_size='14sp',
            bold=True,
            size_hint=(0.30, 1),
            background_normal='',
            background_color=(0.98, 0.62, 0.04, 1),
            color=(1, 1, 1, 1)
        )
        self.wait_btn.bind(on_press=self.toggle_waiting)

        self.start_btn = Button(
            text="START METER",
            font_size='18sp',
            bold=True,
            size_hint=(0.70, 1),
            background_normal='',
            background_color=(0.11, 0.56, 0.25, 1),
            color=(1, 1, 1, 1)
        )
        self.start_btn.bind(on_press=self.toggle_meter)

        ctrl_row.add_widget(self.wait_btn)
        ctrl_row.add_widget(self.start_btn)
        main_layout.add_widget(ctrl_row)

        # 5. 2x2 Metric Cards (Distance, Trip Time, Waiting, Base Fare)
        metrics_grid = GridLayout(
            cols=2,
            size_hint=(1, None),
            height=136,
            spacing=8
        )

        def make_stat_card(title, init_val, val_color=(0.1, 0.1, 0.1, 1)):
            card = BoxLayout(orientation='vertical', padding=[12, 8, 12, 8], spacing=2)
            add_rounded_bg(card, (1, 1, 1, 1), radius=14, border_rgba=(0.86, 0.89, 0.87, 1), border_width=1)
            card.add_widget(Label(text=title, font_size='11sp', color=(0.45, 0.48, 0.46, 1), halign='left', text_size=(140, None)))
            val_lbl = Label(text=init_val, font_size='19sp', bold=True, color=val_color, halign='left', text_size=(140, None))
            card.add_widget(val_lbl)
            return card, val_lbl

        c_dist, self.km_display = make_stat_card("Distance", "0.00 km", (0.08, 0.38, 0.18, 1))
        c_time, self.time_display = make_stat_card("Trip Time", "00:00", (0.10, 0.40, 0.72, 1))
        c_wait, self.wait_display = make_stat_card("Waiting", "00:00", (0.85, 0.35, 0.05, 1))
        c_base, self.base_card_lbl = make_stat_card("Base Fare", f"Rs.{int(self.val_base)} / {self.base_km_limit:.1f}km", (0.15, 0.15, 0.15, 1))

        metrics_grid.add_widget(c_dist)
        metrics_grid.add_widget(c_time)
        metrics_grid.add_widget(c_wait)
        metrics_grid.add_widget(c_base)
        main_layout.add_widget(metrics_grid)

        # 6. Auto Wait Status Banner (Yellow)
        wait_banner = BoxLayout(
            orientation='horizontal',
            size_hint=(1, None),
            height=52,
            padding=[12, 6, 10, 6],
            spacing=8
        )
        add_rounded_bg(wait_banner, (1.0, 0.95, 0.84, 1), radius=14, border_rgba=(0.98, 0.78, 0.36, 1), border_width=1)

        self.wait_banner_lbl = Label(
            text="Auto Wait: Off (Press START)",
            font_size='12sp',
            bold=True,
            color=(0.68, 0.40, 0.02, 1),
            halign='left',
            text_size=(205, None)
        )
        wait_banner.add_widget(self.wait_banner_lbl)

        self.stop_wait_btn = Button(
            text="Stop Wait",
            font_size='11sp',
            bold=True,
            size_hint=(None, 0.78),
            width=78,
            pos_hint={'center_y': 0.5},
            background_normal='',
            background_color=(0.90, 0.97, 0.91, 1),
            color=(0.10, 0.48, 0.20, 1)
        )
        self.stop_wait_btn.bind(on_press=self.stop_wait_explicit)
        wait_banner.add_widget(self.stop_wait_btn)
        main_layout.add_widget(wait_banner)

        # 7. Action Buttons Row: RESET + BILL & PDF / QR + HISTORY (3)
        action_row = BoxLayout(
            orientation='horizontal',
            size_hint=(1, None),
            height=48,
            spacing=6
        )
        self.reset_btn = Button(
            text="RESET",
            font_size='13sp',
            bold=True,
            size_hint=(0.24, 1),
            background_normal='',
            background_color=(0.85, 0.25, 0.20, 1)
        )
        self.reset_btn.bind(on_press=self.reset_meter)

        self.pay_btn = Button(
            text="BILL & PDF / QR",
            font_size='13sp',
            bold=True,
            size_hint=(0.46, 1),
            background_normal='',
            background_color=(0.16, 0.46, 0.86, 1)
        )
        self.pay_btn.bind(on_press=self.show_payment_options)

        self.hist_btn = Button(
            text="HISTORY (3)",
            font_size='12sp',
            bold=True,
            size_hint=(0.30, 1),
            background_normal='',
            background_color=(0.32, 0.24, 0.62, 1)
        )
        self.hist_btn.bind(on_press=self.show_bill_history)

        action_row.add_widget(self.reset_btn)
        action_row.add_widget(self.pay_btn)
        action_row.add_widget(self.hist_btn)
        main_layout.add_widget(action_row)

        # 8. Rate Settings Controls Card
        settings_card = BoxLayout(
            orientation='vertical',
            size_hint=(1, None),
            height=88,
            padding=[8, 6, 8, 8],
            spacing=4
        )
        add_rounded_bg(settings_card, (1, 1, 1, 1), radius=14, border_rgba=(0.86, 0.89, 0.87, 1), border_width=1)
        settings_card.add_widget(Label(
            text="Rate Settings",
            font_size='11sp',
            bold=True,
            color=(0.35, 0.38, 0.36, 1),
            size_hint=(1, 0.26)
        ))

        settings_grid = GridLayout(cols=4, size_hint=(1, 0.74), spacing=4)
        minus_col = (0.85, 0.25, 0.2, 1)
        plus_col = (0.12, 0.52, 0.25, 1)

        # 1. Base Fare
        b_box = BoxLayout(orientation='vertical')
        b_box.add_widget(Label(text="BASE RS", font_size='9sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        b_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        b_m = Button(text="-", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        b_m.bind(on_press=lambda x: self.adjust_rate('base', -5))
        self.b_btn = Button(text=str(int(self.val_base)), font_size='13sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.92, 0.94, 0.93, 1), color=(0.1, 0.1, 0.1, 1))
        self.b_btn.bind(on_press=lambda x: self.open_keypad('base'))
        b_p = Button(text="+", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        b_p.bind(on_press=lambda x: self.adjust_rate('base', 5))
        b_ctrl.add_widget(b_m)
        b_ctrl.add_widget(self.b_btn)
        b_ctrl.add_widget(b_p)
        b_box.add_widget(b_ctrl)

        # 2. Minimum KM
        mkm_box = BoxLayout(orientation='vertical')
        mkm_box.add_widget(Label(text="MIN KM", font_size='9sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        mkm_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        mkm_m = Button(text="-", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        mkm_m.bind(on_press=lambda x: self.adjust_rate('min_km', -0.5))
        self.mkm_btn = Button(text=f"{self.base_km_limit:.1f}", font_size='13sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.92, 0.94, 0.93, 1), color=(0.1, 0.1, 0.1, 1))
        self.mkm_btn.bind(on_press=lambda x: self.open_keypad('min_km'))
        mkm_p = Button(text="+", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        mkm_p.bind(on_press=lambda x: self.adjust_rate('min_km', 0.5))
        mkm_ctrl.add_widget(mkm_m)
        mkm_ctrl.add_widget(self.mkm_btn)
        mkm_ctrl.add_widget(mkm_p)
        mkm_box.add_widget(mkm_ctrl)

        # 3. Per KM
        km_box = BoxLayout(orientation='vertical')
        km_box.add_widget(Label(text="PER KM", font_size='9sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        km_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        km_m = Button(text="-", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        km_m.bind(on_press=lambda x: self.adjust_rate('km', -1))
        self.km_btn = Button(text=str(int(self.val_km)), font_size='13sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.92, 0.94, 0.93, 1), color=(0.1, 0.1, 0.1, 1))
        self.km_btn.bind(on_press=lambda x: self.open_keypad('km'))
        km_p = Button(text="+", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        km_p.bind(on_press=lambda x: self.adjust_rate('km', 1))
        km_ctrl.add_widget(km_m)
        km_ctrl.add_widget(self.km_btn)
        km_ctrl.add_widget(km_p)
        km_box.add_widget(km_ctrl)

        # 4. Wait/Min
        w_box = BoxLayout(orientation='vertical')
        w_box.add_widget(Label(text="WAIT/MIN", font_size='9sp', color=(0.3, 0.3, 0.3, 1), bold=True))
        w_ctrl = BoxLayout(orientation='horizontal', spacing=1)
        w_m = Button(text="-", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=minus_col)
        w_m.bind(on_press=lambda x: self.adjust_rate('wait', -0.5))
        self.w_btn = Button(text=f"{self.val_wait:.1f}", font_size='13sp', bold=True, size_hint=(0.44, 1), background_normal='', background_color=(0.92, 0.94, 0.93, 1), color=(0.1, 0.1, 0.1, 1))
        self.w_btn.bind(on_press=lambda x: self.open_keypad('wait'))
        w_p = Button(text="+", font_size='14sp', bold=True, size_hint=(0.28, 1), background_normal='', background_color=plus_col)
        w_p.bind(on_press=lambda x: self.adjust_rate('wait', 0.5))
        w_ctrl.add_widget(w_m)
        w_ctrl.add_widget(self.w_btn)
        w_ctrl.add_widget(w_p)
        w_box.add_widget(w_ctrl)

        settings_grid.add_widget(b_box)
        settings_grid.add_widget(mkm_box)
        settings_grid.add_widget(km_box)
        settings_grid.add_widget(w_box)
        settings_card.add_widget(settings_grid)
        main_layout.add_widget(settings_card)

        scroll.add_widget(main_layout)
        root.add_widget(scroll)

        self.init_permissions_and_service()
        self.load_state()
        Clock.schedule_interval(self.update_timer, 0.5)
        return root

    def play_calc_sound(self, tone_type='click'):
        if platform == 'android' and self.tone_gen is not None:
            try:
                if tone_type == 'start':
                    self.tone_gen.startTone(ToneGenerator.TONE_PROP_ACK, 120)
                elif tone_type == 'stop':
                    self.tone_gen.startTone(ToneGenerator.TONE_PROP_NACK, 140)
                else:
                    self.tone_gen.startTone(ToneGenerator.TONE_PROP_BEEP, 45)
            except Exception:
                pass

    def init_permissions_and_service(self):
        if platform == 'android':
            try:
                from android.permissions import request_permissions, Permission
                perms = [
                    Permission.ACCESS_FINE_LOCATION,
                    Permission.ACCESS_COARSE_LOCATION
                ]
                if hasattr(Permission, 'ACCESS_BACKGROUND_LOCATION'):
                    perms.append(Permission.ACCESS_BACKGROUND_LOCATION)
                if hasattr(Permission, 'POST_NOTIFICATIONS'):
                    perms.append(Permission.POST_NOTIFICATIONS)
                request_permissions(perms)
            except Exception:
                pass
            self.start_bg_service()

    def start_bg_service(self):
        if platform == 'android':
            try:
                activity = PythonActivity.mActivity
                pkg_name = activity.getPackageName()
                ServiceClass = autoclass(f"{pkg_name}.ServiceGpsservice")
                ServiceClass.start(activity, "")
            except Exception as e:
                self.gps_status_label.text = f"Svc Err: {str(e)[:22]}"

    def on_pause(self):
        self.save_state()
        return True

    def on_resume(self):
        self.sync_from_bg_service()
        self.sync_clock_calculations()
        self.update_ui_labels()

    def on_stop(self):
        self.save_state()

    def set_screen_and_cpu_wake(self, keep_on=True):
        if platform == 'android':
            try:
                activity = PythonActivity.mActivity
                FLAG_KEEP_SCREEN_ON = 128
                def apply_flag():
                    window = activity.getWindow()
                    if keep_on:
                        window.addFlags(FLAG_KEEP_SCREEN_ON)
                    else:
                        window.clearFlags(FLAG_KEEP_SCREEN_ON)
                activity.runOnUiThread(apply_flag)

                pm = activity.getSystemService(Context.POWER_SERVICE)
                if keep_on:
                    if self.wake_lock is None:
                        self.wake_lock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "TamilanAutoMeter::WakeLock")
                    if not self.wake_lock.isHeld():
                        self.wake_lock.acquire()
                else:
                    if self.wake_lock is not None and self.wake_lock.isHeld():
                        self.wake_lock.release()
            except Exception:
                pass

    def sync_from_bg_service(self):
        if not self.is_running:
            return
        live = load_json(LIVE_GPS_FILE, None)
        if live is not None:
            bg_km = live.get("distance_km", 0.0)
            bg_move_ts = live.get("last_move_ts", None)
            bg_status = live.get("status", "GPS: Active")
            self.gps_status_label.text = bg_status

            if self.start_lat is None and live.get("start_lat") is not None:
                self.start_lat = live.get("start_lat")
                self.start_lon = live.get("start_lon")
            if live.get("curr_lat") is not None:
                self.curr_lat = live.get("curr_lat")
                self.curr_lon = live.get("curr_lon")

            if bg_km > self.distance_km:
                self.distance_km = bg_km

            if bg_move_ts is not None and (self.last_gps_move_ts is None or bg_move_ts > self.last_gps_move_ts):
                if self.is_waiting and self.wait_start_ts is not None:
                    self.accumulated_wait_sec += max(0.0, bg_move_ts - self.wait_start_ts)
                    self.wait_start_ts = None
                    self.is_waiting = False
                self.last_gps_move_ts = bg_move_ts

    def sync_clock_calculations(self):
        if not self.is_running or self.trip_start_ts is None:
            return

        now_ts = time.time()
        self.trip_seconds = int(max(0.0, now_ts - self.trip_start_ts))

        if not self.is_waiting:
            if self.last_gps_move_ts is None or (now_ts - self.last_gps_move_ts) >= 2.5:
                self.is_waiting = True
                self.wait_start_ts = self.last_gps_move_ts if self.last_gps_move_ts else now_ts

        current_wait = self.accumulated_wait_sec
        if self.is_waiting and self.wait_start_ts is not None:
            current_wait += max(0.0, now_ts - self.wait_start_ts)

        self.wait_seconds = int(current_wait)
        self.recalculate_fare()

    def open_keypad(self, target):
        self.play_calc_sound('click')
        self.kp_target = target
        self.kp_text = ""

        content = BoxLayout(orientation='vertical', padding=10, spacing=8)
        self.kp_screen = Label(text="0", font_size='32sp', bold=True, size_hint=(1, 0.22), color=(0.1, 1, 0.3, 1))
        content.add_widget(self.kp_screen)

        grid = GridLayout(cols=3, spacing=6, size_hint=(1, 0.63))
        keys = ['1','2','3','4','5','6','7','8','9','C','0','.']
        for k in keys:
            btn = Button(text=k, font_size='22sp', bold=True, background_normal='', background_color=(0.22, 0.25, 0.32, 1))
            btn.bind(on_press=self.kp_press)
            grid.add_widget(btn)
        content.add_widget(grid)

        save_btn = Button(text="SET VALUE", font_size='18sp', bold=True, size_hint=(1, 0.15), background_normal='', background_color=(0.15, 0.68, 0.38, 1))
        save_btn.bind(on_press=self.kp_save)
        content.add_widget(save_btn)

        title_map = {
            'base': 'Enter Base Fare (Rs)',
            'min_km': 'Enter Minimum KM',
            'km': 'Enter Per KM Rate (Rs)',
            'wait': 'Enter Wait/Min Rate (Rs)'
        }
        self.kp_pop = Popup(title=title_map.get(target, "Enter Value"), content=content, size_hint=(0.85, 0.65))
        self.kp_pop.open()

    def kp_press(self, inst):
        self.play_calc_sound('click')
        v = inst.text
        if v == 'C':
            self.kp_text = ""
        else:
            if v == '.' and '.' in self.kp_text:
                return
            self.kp_text += v
        self.kp_screen.text = self.kp_text if self.kp_text else "0"

    def kp_save(self, inst):
        self.play_calc_sound('start')
        if self.kp_text:
            try:
                num = float(self.kp_text)
                if self.kp_target == 'base':
                    self.val_base = max(0.0, num)
                    self.b_btn.text = str(int(self.val_base)) if self.val_base.is_integer() else f"{self.val_base:.1f}"
                elif self.kp_target == 'min_km':
                    self.base_km_limit = max(0.0, num)
                    self.mkm_btn.text = f"{self.base_km_limit:.1f}"
                elif self.kp_target == 'km':
                    self.val_km = max(0.0, num)
                    self.km_btn.text = str(int(self.val_km)) if self.val_km.is_integer() else f"{self.val_km:.1f}"
                elif self.kp_target == 'wait':
                    self.val_wait = max(0.0, num)
                    self.w_btn.text = f"{self.val_wait:.1f}"
                self.recalculate_fare()
                self.update_ui_labels()
                self.save_state()
            except ValueError:
                pass
        self.kp_pop.dismiss()

    def adjust_rate(self, kind, step):
        self.play_calc_sound('click')
        if kind == 'base':
            self.val_base = max(0.0, self.val_base + step)
            self.b_btn.text = str(int(self.val_base)) if self.val_base.is_integer() else f"{self.val_base:.1f}"
        elif kind == 'min_km':
            self.base_km_limit = max(0.0, round(self.base_km_limit + step, 1))
            self.mkm_btn.text = f"{self.base_km_limit:.1f}"
        elif kind == 'km':
            self.val_km = max(0.0, self.val_km + step)
            self.km_btn.text = str(int(self.val_km)) if self.val_km.is_integer() else f"{self.val_km:.1f}"
        elif kind == 'wait':
            self.val_wait = max(0.0, round(self.val_wait + step, 1))
            self.w_btn.text = f"{self.val_wait:.1f}"
        self.recalculate_fare()
        self.update_ui_labels()
        self.save_state()

    def toggle_meter(self, instance):
        now_ts = time.time()
        now_dt = datetime.datetime.now()
        if not self.is_running:
            self.play_calc_sound('start')
            self.is_running = True
            self.trip_id = str(random.randint(100000, 999999))
            self.trip_start_ts = now_ts
            self.pickup_time_str = now_dt.strftime("%A, %d %B %Y at %I:%M %p")
            self.dropoff_time_str = ""
            self.start_lat = None
            self.start_lon = None
            self.curr_lat = None
            self.curr_lon = None
            self.payment_mode = "Cash"

            self.accumulated_wait_sec = 0.0
            self.wait_start_ts = now_ts
            self.is_waiting = True
            self.last_gps_move_ts = None

            self.start_btn.text = "STOP METER"
            self.start_btn.background_color = (0.90, 0.22, 0.22, 1)
            self.set_screen_and_cpu_wake(True)
            self.start_bg_service()
            save_json_atomic(CTRL_FILE, {"running": True, "distance_km": self.distance_km, "reset": False})
            self.save_state()
        else:
            self.play_calc_sound('stop')
            self.sync_from_bg_service()
            self.sync_clock_calculations()
            if self.is_waiting and self.wait_start_ts is not None:
                self.accumulated_wait_sec += max(0.0, now_ts - self.wait_start_ts)
                self.wait_start_ts = None

            self.dropoff_time_str = now_dt.strftime("%A, %d %B %Y at %I:%M %p")
            self.is_running = False
            self.is_waiting = False
            self.start_btn.text = "START METER"
            self.start_btn.background_color = (0.11, 0.56, 0.25, 1)
            self.wait_btn.text = "||  WAIT"
            self.wait_btn.background_color = (0.98, 0.62, 0.04, 1)
            self.gps_status_label.text = "GPS: Stopped"
            self.wait_banner_lbl.text = "Auto Wait: Stopped"
            self.set_screen_and_cpu_wake(False)
            save_json_atomic(CTRL_FILE, {"running": False, "distance_km": self.distance_km, "reset": False})

            bill_record = self.build_current_bill_record()
            self.save_to_history(bill_record)
            self.save_state()
            self.show_payment_options(None)

    def toggle_waiting(self, instance):
        self.play_calc_sound('click')
        if self.is_running:
            now_ts = time.time()
            if not self.is_waiting:
                self.is_waiting = True
                self.wait_start_ts = now_ts
                self.wait_btn.text = "WAITING"
                self.wait_btn.background_color = (0.25, 0.35, 0.85, 1)
            else:
                if self.wait_start_ts is not None:
                    self.accumulated_wait_sec += max(0.0, now_ts - self.wait_start_ts)
                    self.wait_start_ts = None
                self.is_waiting = False
                self.last_gps_move_ts = now_ts
                self.wait_btn.text = "||  WAIT"
                self.wait_btn.background_color = (0.98, 0.62, 0.04, 1)
            self.save_state()

    def stop_wait_explicit(self, instance):
        if self.is_running and self.is_waiting:
            self.toggle_waiting(instance)

    def reset_meter(self, instance):
        self.play_calc_sound('stop')
        self.is_running = False
        self.is_waiting = False
        self.trip_start_ts = None
        self.accumulated_wait_sec = 0.0
        self.wait_start_ts = None
        self.last_gps_move_ts = None

        self.trip_seconds = 0
        self.wait_seconds = 0
        self.distance_km = 0.0

        self.set_screen_and_cpu_wake(False)
        save_json_atomic(CTRL_FILE, {"running": False, "distance_km": 0.0, "reset": True})
        save_json_atomic(LIVE_GPS_FILE, {"distance_km": 0.0, "last_move_ts": None, "status": "Ready (Press START METER)"})

        self.start_btn.text = "START METER"
        self.start_btn.background_color = (0.11, 0.56, 0.25, 1)
        self.wait_btn.text = "||  WAIT"
        self.wait_btn.background_color = (0.98, 0.62, 0.04, 1)
        self.gps_status_label.text = "Ready (Press START METER)"
        self.wait_banner_lbl.text = "Auto Wait: Off (Press START)"

        self.recalculate_fare()
        self.update_ui_labels()

        if os.path.exists(STATE_FILE):
            try:
                os.remove(STATE_FILE)
            except Exception:
                pass

    def recalculate_fare(self):
        distance_cost = 0.0
        if self.distance_km > self.base_km_limit:
            distance_cost = (self.distance_km - self.base_km_limit) * self.val_km

        waiting_cost = (self.wait_seconds / 60.0) * self.val_wait
        self.total_fare = self.val_base + distance_cost + waiting_cost

    def update_ui_labels(self):
        extra_km = max(0.0, self.distance_km - self.base_km_limit)
        dist_cost = extra_km * self.val_km
        wait_cost = (self.wait_seconds / 60.0) * self.val_wait
        wait_min_f = self.wait_seconds / 60.0

        self.fare_display.text = f"Rs. {self.total_fare:.2f}"
        self.km_display.text = f"{self.distance_km:.2f} km"
        self.base_card_lbl.text = f"Rs.{int(self.val_base)} / {self.base_km_limit:.1f}km"

        t_hr = self.trip_seconds // 3600
        t_min = (self.trip_seconds % 3600) // 60
        t_sec = self.trip_seconds % 60
        self.timer_pill.text = f"{t_hr:02d}:{t_min:02d}:{t_sec:02d}"
        self.time_display.text = f"{(self.trip_seconds // 60):02d}:{t_sec:02d}"

        w_min = self.wait_seconds // 60
        w_sec = self.wait_seconds % 60
        self.wait_display.text = f"{w_min:02d}:{w_sec:02d}"

        # Update Breakdown Card
        self.bd_base_l.text = f"Base Fare ({self.base_km_limit:.1f} km)"
        self.bd_base_r.text = f"Rs. {self.val_base:.2f}"
        self.bd_dist_l.text = f"Distance Fare ({extra_km:.2f} km)"
        self.bd_dist_r.text = f"Rs. {dist_cost:.2f}"
        self.bd_wait_l.text = f"Waiting Fare ({wait_min_f:.1f} min)"
        self.bd_wait_r.text = f"Rs. {wait_cost:.2f}"
        self.bd_tot_r.text = f"Rs. {self.total_fare:.2f}"

        if self.is_running:
            if self.is_waiting:
                self.wait_btn.text = "WAITING"
                self.wait_btn.background_color = (0.25, 0.35, 0.85, 1)
                self.wait_banner_lbl.text = f"Waiting - Auto Detected ({w_min:02d}:{w_sec:02d})"
            else:
                self.wait_btn.text = "||  WAIT"
                self.wait_btn.background_color = (0.98, 0.62, 0.04, 1)
                self.wait_banner_lbl.text = "Meter Running - Moving..."

    def update_timer(self, dt):
        now = datetime.datetime.now()
        self.clock_display.text = now.strftime("%d-%m-%Y | %I:%M:%S %p")
        is_night = (now.hour >= 22 or now.hour < 5)
        self.shift_badge.text = "NIGHT" if is_night else "MORNING"

        if self.is_running:
            self.sync_from_bg_service()
            self.sync_clock_calculations()
            self.update_ui_labels()
            if self.trip_seconds % 3 == 0:
                self.save_state()

    def save_state(self):
        data = {
            'is_running': self.is_running,
            'is_waiting': self.is_waiting,
            'trip_id': self.trip_id,
            'trip_start_ts': self.trip_start_ts,
            'pickup_time_str': self.pickup_time_str,
            'dropoff_time_str': self.dropoff_time_str,
            'start_lat': self.start_lat,
            'start_lon': self.start_lon,
            'curr_lat': self.curr_lat,
            'curr_lon': self.curr_lon,
            'payment_mode': self.payment_mode,
            'accumulated_wait_sec': self.accumulated_wait_sec,
            'wait_start_ts': self.wait_start_ts,
            'last_gps_move_ts': self.last_gps_move_ts,
            'trip_seconds': self.trip_seconds,
            'wait_seconds': self.wait_seconds,
            'distance_km': self.distance_km,
            'total_fare': self.total_fare,
            'val_base': self.val_base,
            'base_km_limit': self.base_km_limit,
            'val_km': self.val_km,
            'val_wait': self.val_wait
        }
        save_json_atomic(STATE_FILE, data)

    def load_state(self):
        data = load_json(STATE_FILE, None)
        if data is not None:
            self.is_running = data.get('is_running', False)
            self.is_waiting = data.get('is_waiting', False)
            self.trip_id = data.get('trip_id', str(random.randint(100000, 999999)))
            self.trip_start_ts = data.get('trip_start_ts', None)
            self.pickup_time_str = data.get('pickup_time_str', "")
            self.dropoff_time_str = data.get('dropoff_time_str', "")
            self.start_lat = data.get('start_lat', None)
            self.start_lon = data.get('start_lon', None)
            self.curr_lat = data.get('curr_lat', None)
            self.curr_lon = data.get('curr_lon', None)
            self.payment_mode = data.get('payment_mode', "Cash")
            self.accumulated_wait_sec = data.get('accumulated_wait_sec', 0.0)
            self.wait_start_ts = data.get('wait_start_ts', None)
            self.last_gps_move_ts = data.get('last_gps_move_ts', None)

            self.trip_seconds = data.get('trip_seconds', 0)
            self.wait_seconds = data.get('wait_seconds', 0)
            self.distance_km = data.get('distance_km', 0.0)
            self.total_fare = data.get('total_fare', self.val_base)
            self.val_base = data.get('val_base', 70.0)
            self.base_km_limit = data.get('base_km_limit', 1.5)
            self.val_km = data.get('val_km', 25.0)
            self.val_wait = data.get('val_wait', 1.8)

            self.b_btn.text = str(int(self.val_base))
            self.mkm_btn.text = f"{self.base_km_limit:.1f}"
            self.km_btn.text = str(int(self.val_km))
            self.w_btn.text = f"{self.val_wait:.1f}"

            if self.is_running:
                self.start_bg_service()
                save_json_atomic(CTRL_FILE, {"running": True, "distance_km": self.distance_km, "reset": False})
                self.sync_from_bg_service()
                self.sync_clock_calculations()
                self.start_btn.text = "STOP METER"
                self.start_btn.background_color = (0.90, 0.22, 0.22, 1)
                self.set_screen_and_cpu_wake(True)

            self.update_ui_labels()

    def build_current_bill_record(self):
        extra_km = max(0.0, self.distance_km - self.base_km_limit)
        dist_fare = self.val_base + (extra_km * self.val_km)
        wait_fare = (self.wait_seconds / 60.0) * self.val_wait
        now_str = datetime.datetime.now().strftime("%A, %d %B %Y at %I:%M %p")
        p_time = self.pickup_time_str if self.pickup_time_str else now_str
        d_time = self.dropoff_time_str if self.dropoff_time_str else now_str

        return {
            "trip_id": self.trip_id,
            "short_date": datetime.datetime.now().strftime("%d-%m-%Y %I:%M %p"),
            "distance_km": round(self.distance_km, 2),
            "dist_fare": round(dist_fare, 2),
            "wait_min": max(0, int(round(self.wait_seconds / 60.0))),
            "wait_sec": self.wait_seconds,
            "wait_fare": round(wait_fare, 2),
            "duration_min": max(1, int(round(self.trip_seconds / 60.0))),
            "total_fare": round(self.total_fare, 2),
            "payment_mode": self.payment_mode,
            "pickup_time": p_time,
            "dropoff_time": d_time,
            "pickup_addr": resolve_address(self.start_lat, self.start_lon),
            "dropoff_addr": resolve_address(self.curr_lat, self.curr_lon),
            "upi_id": self.upi_id
        }

    def save_to_history(self, record):
        history = load_json(HISTORY_FILE, [])
        history = [h for h in history if h.get("trip_id") != record["trip_id"]]
        history.insert(0, record)
        history = history[:3]
        save_json_atomic(HISTORY_FILE, history)

    def _create_raw_pdf(self, pdf_path, lines):
        def esc(s):
            s = s.encode('latin-1', 'replace').decode('latin-1')
            return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')

        content_ops = ["BT", "/F1 12 Tf", "40 790 Td"]
        for text, font_size, bold, dy in lines:
            font_tag = "/F2" if bold else "/F1"
            content_ops.append(f"0 {dy} Td")
            content_ops.append(f"{font_tag} {font_size} Tf")
            content_ops.append(f"({esc(text)}) Tj")
        content_ops.append("ET")
        stream_data = "\n".join(content_ops).encode('latin-1')

        objs = []
        objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        objs.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
        objs.append(
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\nendobj\n"
        )
        objs.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
        objs.append(b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n")
        objs.append(
            f"6 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode('latin-1')
            + stream_data + b"\nendstream\nendobj\n"
        )

        pdf_bytes = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for obj in objs:
            offsets.append(len(pdf_bytes))
            pdf_bytes.extend(obj)

        xref_pos = len(pdf_bytes)
        pdf_bytes.extend(f"xref\n0 {len(objs) + 1}\n".encode('latin-1'))
        pdf_bytes.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            pdf_bytes.extend(f"{off:010d} 00000 n \n".encode('latin-1'))

        pdf_bytes.extend(
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode('latin-1')
        )
        with open(pdf_path, "wb") as f:
            f.write(pdf_bytes)

   def _save_pdf_to_downloads_and_get_uri(self, local_pdf_path, file_name):
        return None
(self, local_pdf_path, file_name):
        activity = PythonActivity.mActivity
        resolver = activity.getContentResolver()
        values = ContentValues()
        values.put(MediaStoreMediaColumns.DISPLAY_NAME, JString(file_name))
        values.put(MediaStoreMediaColumns.MIME_TYPE, JString("application/pdf"))
        values.put(MediaStoreMediaColumns.RELATIVE_PATH, JString(Environment.DIRECTORY_DOWNLOADS))

        collection = MediaStoreDownloads.EXTERNAL_CONTENT_URI
        item_uri = resolver.insert(collection, values)
        if item_uri is not None:
            out_stream = resolver.openOutputStream(item_uri)
            with open(local_pdf_path, "rb") as f:
                data = f.read()
            out_stream.write(bytearray(data))
            out_stream.flush()
            out_stream.close()
            return item_uri
        return None

    def generate_and_share_pdf(self, record):
        self.play_calc_sound('click')

        p_addr = record['pickup_addr']
        d_addr = record['dropoff_addr']
        p_lines = [p_addr[i:i+68] for i in range(0, len(p_addr), 68)] or ["Madurai"]
        d_lines = [d_addr[i:i+68] for i in range(0, len(d_addr), 68)] or ["Madurai"]

        lines = [
            ("TAMILAN AUTO METER", 20, True, 0),
            (f"Trip #{record['trip_id']}", 12, False, -20),
            ("--------------------------------------------------------------------------", 10, False, -16),
            ("FARE SUMMARY", 14, True, -24),
            (f"Distance ({record['distance_km']:.2f} km)          :  Rs. {record['dist_fare']:.2f}", 12, False, -22),
            (f"Waiting Charge ({record['wait_min']} min)   :  Rs. {record['wait_fare']:.2f}", 12, False, -20),
            (f"Trip Duration                :  {record['duration_min']} min", 12, False, -20),
            ("--------------------------------------------------------------------------", 10, False, -16),
            (f"TOTAL FARE                   :  Rs. {record['total_fare']:.2f}", 16, True, -24),
            (f"Payment Mode: {record['payment_mode']}   |   UPI: {record['upi_id']}", 11, True, -22),
            ("--------------------------------------------------------------------------", 10, False, -18),
            ("TRIP DETAILS", 14, True, -24),
            (f"Pickup  : {record['pickup_time']}", 11, True, -20),
        ]
        for pl in p_lines[:3]:
            lines.append((f"  {pl}", 10, False, -15))

        lines.append((f"Drop-Off: {record['dropoff_time']}", 11, True, -22))
        for dl in d_lines[:3]:
            lines.append((f"  {dl}", 10, False, -15))

        lines.extend([
            ("--------------------------------------------------------------------------", 10, False, -22),
            ("Vehicle: Auto Ride   |   Thank You! Safe Journey!", 11, True, -20),
        ])

        file_name = f"TamilanAuto_Bill_{record['trip_id']}.pdf"
        if platform == 'android':
            activity = PythonActivity.mActivity
            ext_dir = activity.getExternalFilesDir(None)
            base_dir = ext_dir.getAbsolutePath() if ext_dir else os.getcwd()
            pdf_path = os.path.join(base_dir, file_name)
        else:
            pdf_path = os.path.abspath(file_name)

        self._create_raw_pdf(pdf_path, lines)

        if platform == 'android':
            try:
                activity = PythonActivity.mActivity
                content_uri = None
                try:
                    content_uri = self._save_pdf_to_downloads_and_get_uri(pdf_path, file_name)
                except Exception:
                    content_uri = None

                if content_uri is None:
                    content_uri = Uri.fromFile(File(pdf_path))

                send_intent = Intent(Intent.ACTION_SEND)
                send_intent.setType(JString("application/pdf"))
                send_intent.putExtra(Intent.EXTRA_STREAM, cast('android.os.Parcelable', content_uri))
                msg_text = f"Tamilan Auto Ride Receipt - Trip #{record['trip_id']} (Total: Rs {record['total_fare']:.2f})"
                send_intent.putExtra(Intent.EXTRA_TEXT, JString(msg_text))
                send_intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)

                chooser = Intent.createChooser(cast('android.content.Intent', send_intent), cast('java.lang.CharSequence', JString("Share PDF Bill via")))
                activity.startActivity(chooser)
            except Exception as e:
                self.show_info_popup("PDF Saved in Downloads", f"File: {file_name}\nNote: {str(e)[:45]}")
        else:
            self.show_info_popup("PDF Created", f"PDF saved successfully:\n{pdf_path}")

    def open_pdf_viewer(self, record):
        self.play_calc_sound('click')
        p_addr = record['pickup_addr']
        d_addr = record['dropoff_addr']
        p_lines = [p_addr[i:i+68] for i in range(0, len(p_addr), 68)] or ["Madurai"]
        d_lines = [d_addr[i:i+68] for i in range(0, len(d_addr), 68)] or ["Madurai"]

        lines = [
            ("TAMILAN AUTO METER", 20, True, 0),
            (f"Trip #{record['trip_id']}", 12, False, -20),
            ("--------------------------------------------------------------------------", 10, False, -16),
            ("FARE SUMMARY", 14, True, -24),
            (f"Distance ({record['distance_km']:.2f} km)          :  Rs. {record['dist_fare']:.2f}", 12, False, -22),
            (f"Waiting Charge ({record['wait_min']} min)   :  Rs. {record['wait_fare']:.2f}", 12, False, -20),
            (f"Trip Duration                :  {record['duration_min']} min", 12, False, -20),
            ("--------------------------------------------------------------------------", 10, False, -16),
            (f"TOTAL FARE                   :  Rs. {record['total_fare']:.2f}", 16, True, -24),
            (f"Payment Mode: {record['payment_mode']}   |   UPI: {record['upi_id']}", 11, True, -22),
            ("--------------------------------------------------------------------------", 10, False, -18),
            ("TRIP DETAILS", 14, True, -24),
            (f"Pickup  : {record['pickup_time']}", 11, True, -20),
        ]
        for pl in p_lines[:3]:
            lines.append((f"  {pl}", 10, False, -15))
        lines.append((f"Drop-Off: {record['dropoff_time']}", 11, True, -22))
        for dl in d_lines[:3]:
            lines.append((f"  {dl}", 10, False, -15))
        lines.extend([
            ("--------------------------------------------------------------------------", 10, False, -22),
            ("Vehicle: Auto Ride   |   Thank You! Safe Journey!", 11, True, -20),
        ])

        file_name = f"TamilanAuto_Bill_{record['trip_id']}.pdf"
        if platform == 'android':
            activity = PythonActivity.mActivity
            ext_dir = activity.getExternalFilesDir(None)
            base_dir = ext_dir.getAbsolutePath() if ext_dir else os.getcwd()
            pdf_path = os.path.join(base_dir, file_name)
            self._create_raw_pdf(pdf_path, lines)
            try:
                content_uri = self._save_pdf_to_downloads_and_get_uri(pdf_path, file_name)
                if content_uri is None:
                    content_uri = Uri.fromFile(File(pdf_path))
                view_intent = Intent(Intent.ACTION_VIEW)
                view_intent.setDataAndType(content_uri, JString("application/pdf"))
                view_intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                activity.startActivity(view_intent)
            except Exception as e:
                self.show_info_popup("PDF Saved in Downloads", f"Saved to Downloads/{file_name}\n{str(e)[:40]}")

    def show_info_popup(self, title, msg):
        box = BoxLayout(orientation='vertical', padding=12, spacing=8)
        box.add_widget(Label(text=msg, font_size='14sp', bold=True, color=(1, 1, 1, 1)))
        ok = Button(text="OK", size_hint=(1, 0.3), background_normal='', background_color=(0.15, 0.68, 0.38, 1))
        box.add_widget(ok)
        p = Popup(title=title, content=box, size_hint=(0.88, 0.42))
        ok.bind(on_press=p.dismiss)
        p.open()

    def show_bill_history(self, instance):
        self.play_calc_sound('click')
        history = load_json(HISTORY_FILE, [])

        box = BoxLayout(orientation='vertical', padding=10, spacing=8)
        if not history:
            box.add_widget(Label(
                text="No recent trips found.\nFinish a trip (STOP) to save bill history!",
                font_size='15sp',
                bold=True,
                halign='center',
                color=(1, 1, 1, 1)
            ))
        else:
            for idx, rec in enumerate(history[:3]):
                row = BoxLayout(orientation='horizontal', spacing=5, size_hint=(1, 0.25))
                info_txt = (
                    f"#{idx+1} | Trip #{rec['trip_id']}\n"
                    f"{rec['short_date']}\n"
                    f"{rec['distance_km']:.2f}km | Rs.{rec['total_fare']:.2f}"
                )
                lbl = Label(
                    text=info_txt,
                    font_size='12sp',
                    bold=True,
                    halign='left',
                    color=(1, 1, 1, 1),
                    size_hint=(0.52, 1)
                )
                view_b = Button(
                    text="OPEN",
                    font_size='12sp',
                    bold=True,
                    size_hint=(0.23, 1),
                    background_normal='',
                    background_color=(0.15, 0.68, 0.38, 1)
                )
                view_b.bind(on_press=lambda inst, r=rec: self.open_pdf_viewer(r))

                pdf_b = Button(
                    text="SHARE",
                    font_size='12sp',
                    bold=True,
                    size_hint=(0.25, 1),
                    background_normal='',
                    background_color=(0.85, 0.25, 0.2, 1)
                )
                pdf_b.bind(on_press=lambda inst, r=rec: self.generate_and_share_pdf(r))
                row.add_widget(lbl)
                row.add_widget(view_b)
                row.add_widget(pdf_b)
                box.add_widget(row)

        close_b = Button(
            text="CLOSE",
            font_size='15sp',
            bold=True,
            size_hint=(1, 0.18),
            background_normal='',
            background_color=(0.35, 0.35, 0.35, 1)
        )
        box.add_widget(close_b)

        hist_pop = Popup(title="Last 3 Trips Bill History", content=box, size_hint=(0.95, 0.65))
        close_b.bind(on_press=lambda x: (self.play_calc_sound('click'), hist_pop.dismiss()))
        hist_pop.open()

    def show_payment_options(self, instance):
        if instance is not None:
            self.play_calc_sound('click')

        rec = self.build_current_bill_record()
        summary = (
            f"Trip #{rec['trip_id']}  |  Mode: {rec['payment_mode']}\n"
            f"Distance: {rec['distance_km']:.2f} km  (Rs. {rec['dist_fare']:.2f})\n"
            f"Waiting: {rec['wait_min']} min  (Rs. {rec['wait_fare']:.2f})\n"
            f"Duration: {rec['duration_min']} min\n"
            f"TOTAL FARE: Rs. {rec['total_fare']:.2f}"
        )

        box = BoxLayout(orientation='vertical', padding=12, spacing=8)
        box.add_widget(Label(
            text=summary,
            font_size='14sp',
            bold=True,
            halign='left',
            color=(1, 1, 1, 1),
            size_hint=(1, 0.42)
        ))

        row1 = BoxLayout(orientation='horizontal', spacing=8, size_hint=(1, 0.18))
        cash_btn = Button(text="CASH PAID", font_size='14sp', bold=True, background_normal='', background_color=(0.15, 0.68, 0.38, 1))
        cash_btn.bind(on_press=self.pay_cash)
        qr_btn = Button(text="UPI QR CODE", font_size='14sp', bold=True, background_normal='', background_color=(0.2, 0.5, 0.9, 1))
        qr_btn.bind(on_press=self.show_qr)
        row1.add_widget(cash_btn)
        row1.add_widget(qr_btn)
        box.add_widget(row1)

        row2 = BoxLayout(orientation='horizontal', spacing=6, size_hint=(1, 0.18))
        open_btn = Button(text="OPEN PDF", font_size='13sp', bold=True, background_normal='', background_color=(0.9, 0.55, 0.1, 1))
        open_btn.bind(on_press=lambda x: self.open_pdf_viewer(self.build_current_bill_record()))
        pdf_btn = Button(text="SHARE PDF", font_size='13sp', bold=True, background_normal='', background_color=(0.85, 0.25, 0.2, 1))
        pdf_btn.bind(on_press=lambda x: self.generate_and_share_pdf(self.build_current_bill_record()))
        close_btn = Button(text="CLOSE", font_size='13sp', bold=True, background_normal='', background_color=(0.35, 0.35, 0.35, 1))
        row2.add_widget(open_btn)
        row2.add_widget(pdf_btn)
        row2.add_widget(close_btn)
        box.add_widget(row2)

        self.pay_pop = Popup(title="Trip Summary & PDF Bill", content=box, size_hint=(0.94, 0.62))
        close_btn.bind(on_press=lambda x: (self.play_calc_sound('click'), self.pay_pop.dismiss()))
        self.pay_pop.open()

    def pay_cash(self, inst):
        self.play_calc_sound('start')
        self.payment_mode = "Cash"
        rec = self.build_current_bill_record()
        self.save_to_history(rec)
        self.save_state()
        if hasattr(self, 'pay_pop'):
            self.pay_pop.dismiss()
        self.generate_and_share_pdf(rec)

    def show_qr(self, inst):
        self.play_calc_sound('click')
        self.payment_mode = "UPI QR"
        rec = self.build_current_bill_record()
        self.save_to_history(rec)
        self.save_state()
        if hasattr(self, 'pay_pop'):
            self.pay_pop.dismiss()

        final_amt = f"{self.total_fare:.2f}"
        upi_url = f"upi://pay?pa={self.upi_id}&pn=TamilanAuto&am={final_amt}&cu=INR"

        qr = qrcode.QRCode(box_size=8, border=2)
        qr.add_data(upi_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")

        qr_path = "fare_qr.png"
        img.save(qr_path)

        box = BoxLayout(orientation='vertical', padding=12, spacing=8)
        box.add_widget(Label(
            text=f"Total Fare: Rs. {final_amt}",
            font_size='20sp',
            bold=True,
            size_hint=(1, 0.12),
            color=(0.3, 1.0, 0.4, 1)
        ))

        qr_image = Image(source=qr_path, size_hint=(1, 0.68))
        qr_image.reload()
        box.add_widget(qr_image)

        btn_r = BoxLayout(orientation='horizontal', spacing=8, size_hint=(1, 0.16))
        pdf_b = Button(text="SHARE PDF BILL", font_size='14sp', bold=True, background_normal='', background_color=(0.85, 0.25, 0.2, 1))
        pdf_b.bind(on_press=lambda x: self.generate_and_share_pdf(rec))
        close_btn = Button(text="CLOSE", font_size='14sp', bold=True, background_normal='', background_color=(0.35, 0.35, 0.35, 1))
        btn_r.add_widget(pdf_b)
        btn_r.add_widget(close_btn)
        box.add_widget(btn_r)

        pop = Popup(title="Scan UPI QR", content=box, size_hint=(0.9, 0.78))
        close_btn.bind(on_press=lambda x: (self.play_calc_sound('click'), pop.dismiss()))
        pop.open()


if __name__ == '__main__':
    TaxiMeterApp().run()
