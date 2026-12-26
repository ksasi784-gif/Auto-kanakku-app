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
