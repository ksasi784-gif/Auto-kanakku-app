import os
import json
import math
import time
from jnius import autoclass, PythonJavaClass, java_method

PythonService = autoclass('org.kivy.android.PythonService')
Context = autoclass('android.content.Context')
LocationManager = autoclass('android.location.LocationManager')
Looper = autoclass('android.os.Looper')
Build = autoclass('android.os.Build')
NotificationManager = autoclass('android.app.NotificationManager')
NotificationChannel = autoclass('android.app.NotificationChannel')
NotificationBuilder = autoclass('android.app.Notification$Builder')
ServiceInfo = autoclass('android.content.pm.ServiceInfo')

CTRL_FILE = "meter_ctrl.json"
LIVE_GPS_FILE = "gps_live.json"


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


class ServiceLocationListener(PythonJavaClass):
    __javainterfaces__ = ['android/location/LocationListener']
    __javacontext__ = 'app'

    def __init__(self, tracker):
        super().__init__()
        self.tracker = tracker

    def _handle(self, location):
        if location is not None:
            lat = location.getLatitude()
            lon = location.getLongitude()
            has_spd = location.hasSpeed()
            speed = location.getSpeed() if has_spd else 0.0
            accuracy = location.getAccuracy() if location.hasAccuracy() else 50.0
            self.tracker.on_location(lat, lon, speed, has_spd, accuracy)

    @java_method('(Landroid/location/Location;)V', name='onLocationChanged')
    def onLocationChangedSingle(self, location):
        self._handle(location)

    @java_method('(Ljava/util/List;)V', name='onLocationChanged')
    def onLocationChangedList(self, locations):
        if locations is not None and locations.size() > 0:
            self._handle(locations.get(locations.size() - 1))

    @java_method('(I)V')
    def onFlushComplete(self, requestCode):
        pass

    @java_method('(Ljava/lang/String;ILandroid/os/Bundle;)V')
    def onStatusChanged(self, provider, status, extras):
        pass

    @java_method('(Ljava/lang/String;)V')
    def onProviderEnabled(self, provider):
        pass

    @java_method('(Ljava/lang/String;)V')
    def onProviderDisabled(self, provider):
        pass


class BackgroundGpsTracker:
    def __init__(self):
        self.service = PythonService.mService
        self.loc_manager = self.service.getSystemService(Context.LOCATION_SERVICE)
        self.listener = ServiceLocationListener(self)
        self.is_tracking = False
        self.start_lat = None
        self.start_lon = None
        self.curr_lat = None
        self.curr_lon = None
        self.last_lat = None
        self.last_lon = None
        self.lock_count = 0
        self.distance_km = 0.0
        self.last_move_ts = None

    def start_foreground_notif(self):
        try:
            channel_id = "tamilan_auto_gps"
            nm = self.service.getSystemService(Context.NOTIFICATION_SERVICE)
            if Build.VERSION.SDK_INT >= 26:
                channel = NotificationChannel(
                    channel_id, "Tamilan Auto GPS", NotificationManager.IMPORTANCE_LOW
                )
                nm.createNotificationChannel(channel)
                builder = NotificationBuilder(self.service, channel_id)
            else:
                builder = NotificationBuilder(self.service)

            builder.setContentTitle("Tamilan Auto Meter")
            builder.setContentText("Background GPS Tracking Active...")
            builder.setSmallIcon(self.service.getApplicationInfo().icon)
            builder.setOngoing(True)
            notif = builder.build()

            if Build.VERSION.SDK_INT >= 29:
                try:
                    self.service.startForeground(
                        101, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
                    )
                    return
                except Exception:
                    pass
            try:
                self.service.startForeground(101, notif)
            except Exception:
                pass
        except Exception:
            pass

    def calc_dist(self, lat1, lon1, lat2, lon2):
        r = 6371.0
        d_lat = math.radians(lat2 - lat1)
        d_lon = math.radians(lon2 - lon1)
        a = (
            math.sin(d_lat / 2) ** 2
            + math.cos(math.radians(lat1))
            * math.cos(math.radians(lat2))
            * math.sin(d_lon / 2) ** 2
        )
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return r * c

    def on_location(self, lat, lon, speed, has_spd, accuracy):
        if not self.is_tracking or lat is None or lon is None:
            return

        now_ts = time.time()
        spd_kmh = speed * 3.6 if (has_spd and speed) else 0.0
        state_txt = "MOVING" if spd_kmh >= 3.0 else "STOPPED"
        status_msg = f"GPS: {state_txt} ({spd_kmh:.1f} km/h | Acc: {int(accuracy)}m)"

        self.curr_lat = lat
        self.curr_lon = lon
        if self.start_lat is None:
            self.start_lat = lat
            self.start_lon = lon

        # துல்லியம் 30 மீட்டருக்குள் இருந்தால் எடுத்துக்கொள்ளவும்
        if accuracy is not None and accuracy > 30.0:
            self.write_live(status_msg)
            return

        if self.lock_count == 0 or self.last_lat is None:
            self.last_lat = lat
            self.last_lon = lon
            self.lock_count = 1
            self.write_live(status_msg)
            return

        dist = self.calc_dist(self.last_lat, self.last_lon, lat, lon)
        moving = False
        if has_spd:
            if spd_kmh >= 3.0 and 0.001 <= dist <= 0.300:
                moving = True
        else:
            if 0.003 <= dist <= 0.300:
                moving = True

        if moving:
            self.distance_km += dist
            self.last_move_ts = now_ts
            self.last_lat = lat
            self.last_lon = lon
        else:
            if spd_kmh < 1.5:
                self.last_lat = lat
                self.last_lon = lon

        self.write_live(status_msg)

    def write_live(self, status_msg):
        save_json_atomic(LIVE_GPS_FILE, {
            "distance_km": self.distance_km,
            "last_move_ts": self.last_move_ts,
            "status": status_msg,
            "start_lat": self.start_lat,
            "start_lon": self.start_lon,
            "curr_lat": self.curr_lat,
            "curr_lon": self.curr_lon,
            "updated_ts": time.time()
        })

    def start_gps(self, initial_km=0.0):
        if not self.is_tracking:
            self.is_tracking = True
            self.distance_km = initial_km
            self.start_lat = None
            self.start_lon = None
            self.curr_lat = None
            self.curr_lon = None
            self.last_lat = None
            self.last_lon = None
            self.lock_count = 0
            try:
                self.loc_manager.requestLocationUpdates(
                    LocationManager.GPS_PROVIDER, 1000, 0.0, self.listener, Looper.getMainLooper()
                )
            except Exception:
                pass
            self.write_live("GPS: Searching Satellites...")

    def stop_gps(self):
        if self.is_tracking:
            self.is_tracking = False
            try:
                self.loc_manager.removeUpdates(self.listener)
            except Exception:
                pass
            self.write_live("GPS: Stopped")

    def run_loop(self):
        self.start_foreground_notif()
        while True:
            try:
                ctrl = load_json(CTRL_FILE, {"running": False, "distance_km": 0.0})
                if ctrl.get("running", False):
                    if not self.is_tracking:
                        self.start_gps(ctrl.get("distance_km", 0.0))
                else:
                    if self.is_tracking:
                        self.stop_gps()
                    if ctrl.get("reset", False):
                        self.distance_km = 0.0
                        self.last_move_ts = None
                        self.start_lat = None
                        self.start_lon = None
                        self.curr_lat = None
                        self.curr_lon = None
                        self.write_live("GPS: Ready (Press START)")
            except Exception:
                pass
            time.sleep(1.0)


if __name__ == '__main__':
    try:
        tracker = BackgroundGpsTracker()
        tracker.run_loop()
    except Exception:
        pass
