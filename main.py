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

        # 5. 2x2 Metric Cards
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

        try:
            self.load_state()
        except Exception:
            pass
        Clock.schedule_once(lambda dt: self.init_permissions_and_service(), 0.5)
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
        try:
            self.save_state()
        except Exception:
            pass
        return True

    def on_resume(self):
        try:
            self.sync_from_bg_service()
            self.sync_clock_calculations()
            self.update_ui_labels()
        except Exception:
            pass

    def on_stop(self):
        try:
            self.save_state()
        except Exception:
            pass

    def set_screen_and_cpu_wake(self, keep_on=True):
        if platform == 'android':
            try:
                activity = PythonActivity.mActivity
                FLAG_KEEP_SCREEN_ON = 128

                def apply_flag():
                    try:
                        window = activity.getWindow()
                        if keep_on:
                            window.addFlags(FLAG_KEEP_SCREEN_ON)
                        else:
                            window.clearFlags(FLAG_KEEP_SCREEN_ON)
                    except Exception:
                        pass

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
        try:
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
        except Exception:
            pass

    def sync_clock_calculations(self):
        if not self.is_running or self.trip_start_ts is None:
            return
        try:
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
        except Exception:
            pass


