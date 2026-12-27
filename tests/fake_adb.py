#!/usr/bin/env python3
"""Stand-in for adb with one emulator and one phone. State lives in $FAKE_ADB_DIR."""
import sys,time,struct,zlib,os
a=sys.argv[1:]; ser=None
if a[:1]==["-s"]: ser=a[1]; a=a[2:]
c=" ".join(a); st=os.environ["FAKE_ADB_DIR"]+"/state_"; 
def png(w=360,h=760,col=(240,244,247)):
    raw=b"".join(b"\0"+bytes(col)*w for _ in range(h)); ch=lambda t,d: struct.pack(">I",len(d))+t+d+struct.pack(">I",zlib.crc32(t+d))
    return b"\x89PNG\r\n\x1a\n"+ch(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+ch(b"IDAT",zlib.compress(raw))+ch(b"IEND",b"")
o=print
open(os.environ["FAKE_ADB_DIR"]+"/adb.log","a").write(c+"\n")
if a[:1]==["devices"]: o("List of devices attached\nemulator-5554 device model:Pixel\nR58N123 device model:Real\n")
elif "screencap" in c: sys.stdout.buffer.write(png())
elif "ro.kernel.qemu" in c: o("0" if ser=="R58N123" else "1")
elif "resolve-activity" in c: o("priority=0\ncom.example.demo_pair/.MainActivity")
elif "am start" in c: o("Status: ok\nLaunchState: COLD\nTotalTime: 812\nWaitTime: 830\nComplete")
elif "pidof" in c: o("" if os.path.exists(st+"dead") else "4242")
elif "am kill" in c: open(st+"dead","w")
elif "am force-stop" in c: os.path.exists(st+"dead") and os.remove(st+"dead")
elif "cat /sdcard/audit_ui.xml" in c: o('<?xml version="1.0"?><hierarchy><node class="android.widget.EditText" resource-id="email_field" text="anna@example.com" content-desc="" clickable="true" enabled="true" bounds="[10,100][350,160]"/><node class="android.view.View" resource-id="login_button" text="" content-desc="Sign in" clickable="true" enabled="true" bounds="[10,200][350,260]"/></hierarchy>')
elif a[:1]==["logcat"] and "-c" not in a:
    for i in range(50): o(f"12-27 10:00:{i%60:02}.000  4242  4260 I flutter : tick {i}",flush=True)
    o("12-27 10:01:00.000  4242  4260 E flutter : [ERROR:flutter/runtime/dart_vm_initializer.cc(41)] Unhandled Exception: Null check operator used on a null value\n12-27 10:01:00.000  4242  4260 E flutter : #0 BookingCubit.confirm (package:demo_pair/booking_cubit.dart:88:20)\n12-27 10:01:01.000 4242 4260 I flutter : Authorization: Bearer abcdef1234567890TOKEN",flush=True); time.sleep(60)
elif "airplane_mode_on" in c: o("1" if os.path.exists(st+"air") else "0")
elif "airplane-mode enable" in c: open(st+"air","w")
elif "airplane-mode disable" in c: os.path.exists(st+"air") and os.remove(st+"air")
elif "meminfo" in c: o("           TOTAL PSS:   154320            TOTAL RSS:   220000")
elif "gfxinfo" in c: o("Total frames rendered: 120\nJanky frames: 9 (7.50%)\n90th percentile: 14ms\n99th percentile: 32ms")
elif "top -b" in c: o("  PID USER\n 4242 u0_a1 10 -10 14G 210M 120M S 6.3 4.1 0:10 com.example\n")
elif "dumpsys package" in c: o("versionCode=27\nversionName=1.4.0\nflags=[ HAS_CODE DEBUGGABLE ]")
elif "ping" in c: o("down" if os.path.exists(st+"air") else "up")
elif "wm size" in c: o("Physical size: 1080x2400")
elif "getprop" in c: o({"model":"Pixel 8","release":"16","sdk":"36","abi":"arm64-v8a"}.get(c.split(".")[-1],"x"))
else: o("Success")
