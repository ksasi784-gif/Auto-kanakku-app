[app]
title = Tamilan Auto Meter
package.name = tamilanautometer
package.domain = org.sasi.meter
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf
version = 0.1
icon.filename = icon.png
requirements = python3,kivy,qrcode,pillow,pyjnius,fpdf2,geopy,geographiclib,requests,urllib3,certifi,charset-normalizer,idna
services = Gpsservice:service.py:foreground
orientation = portrait
fullscreen = 0
android.archs = arm64-v8a
android.api = 33
android.minapi = 21
android.ndk = 25b
android.build_tools_version = 34.0.0
android.accept_sdk_license = True
android.permissions = INTERNET, ACCESS_FINE_LOCATION, ACCESS_COARSE_LOCATION, ACCESS_BACKGROUND_LOCATION, FOREGROUND_SERVICE, FOREGROUND_SERVICE_LOCATION, WAKE_LOCK, POST_NOTIFICATIONS

[buildozer]
log_level = 2
warn_on_root = 1
 
