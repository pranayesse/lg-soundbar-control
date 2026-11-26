"""Control an LG Wi-Fi soundbar (tested on SC9S) from your computer.

GUI:   python lg_soundbar.py
Tray:  python lg_soundbar.py tray      (Windows: Ctrl+Alt+H = switch to HDMI)
CLI:   python lg_soundbar.py status
       python lg_soundbar.py vol 30 | vol +5 | vol -5
       python lg_soundbar.py mute | unmute | togglemute
       python lg_soundbar.py input HDMI | input Bluetooth
       python lg_soundbar.py mode Cinema
       python lg_soundbar.py night on|off
       python lg_soundbar.py woofer 3
       python lg_soundbar.py find          (scan the LAN for the soundbar)
       python lg_soundbar.py --ip 192.168.1.50 status

Protocol: TCP 9741, AES-encrypted JSON (via the `temescal` library).
"""
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time

import temescal

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

APP_DIR = os.environ.get("LG_SOUNDBAR_HOME") or os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
LOG_FILE = os.path.join(APP_DIR, "soundbar.log")
ERROR_LOG = os.path.join(APP_DIR, "error.log")
KEEPALIVE_WAV = os.path.join(APP_DIR, "keepalive.wav")

SOUNDBAR_IP = None  # resolved at startup: --ip, $LG_SOUNDBAR_IP, settings.json, or a LAN scan
HDMI_INPUT = temescal.HDMI


def name_of(names, i):
    return names[i] if 0 <= i < len(names) else f"Mode {i}"


# ----------------------------------------------------------------- settings / log

def load_settings():
    s = {"ip": None, "keep_alive": True, "keep_hdmi": True, "keep_awake": True}
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w") as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


def log(text):
    try:
        if os.path.getsize(LOG_FILE) > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
    except OSError:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
    except OSError:
        pass


def open_file(path):
    if IS_WIN:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", path])


# ----------------------------------------------------------------- discovery

def find_soundbar(timeout=0.3):
    """Scan the local /24 for something listening on port 9741."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))  # no packet is sent; this just picks the LAN interface
    prefix = s.getsockname()[0].rsplit(".", 1)[0]
    s.close()
    found = []

    def probe(ip):
        try:
            with socket.create_connection((ip, 9741), timeout=timeout):
                found.append(ip)
        except OSError:
            pass

    threads = [threading.Thread(target=probe, args=(f"{prefix}.{i}",)) for i in range(1, 255)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return found[0] if found else None


def resolve_ip(cli_ip=None):
    """--ip beats $LG_SOUNDBAR_IP beats settings.json; otherwise scan and remember."""
    ip = cli_ip or os.environ.get("LG_SOUNDBAR_IP")
    if ip:
        return ip
    settings = load_settings()
    if settings.get("ip"):
        return settings["ip"]
    ip = find_soundbar()
    if not ip:
        sys.exit("No soundbar found on your network. Pass --ip <address> or set LG_SOUNDBAR_IP.")
    settings["ip"] = ip
    save_settings(settings)
    return ip


class Soundbar:
    """Collects state pushed back by the soundbar and sends commands from a
    worker thread, reconnecting whenever the connection has dropped."""

    def __init__(self, ip, on_update=None):
        self.ip = ip
        self.state = {}
        self.connected = False
        self.attempted = False
        self.on_update = on_update
        self.dev = None
        self._jobs = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def _cb(self, resp):
        data = resp.get("data")
        if isinstance(data, dict):
            self.state.update(data)
            if self.on_update:
                self.on_update(data)

    def _alive(self):
        return self.dev is not None and self.dev.thread.is_alive()

    def _connect(self):
        try:
            if self.dev is not None:
                self.dev.socket.close()
        except OSError:
            pass
        self.dev = None
        try:
            self.dev = temescal.temescal(self.ip, callback=self._cb)
            self.connected = True
        except OSError:
            self.connected = False
        self.attempted = True
        if self.on_update:
            self.on_update({})

    def _worker(self):
        while True:
            name, args = self._jobs.get()
            for _ in range(2):
                if not self._alive():
                    self._connect()
                if not self.connected:
                    break
                try:
                    getattr(self.dev, name)(*args)
                    break
                except OSError:
                    self.dev = None

    def call(self, name, *args):
        """Queue a temescal method call, e.g. call("set_volume", 20)."""
        self._jobs.put((name, args))

    def refresh(self):
        for f in ("get_info", "get_func", "get_eq", "get_settings"):
            self.call(f)

    def wait_for(self, *keys, timeout=4):
        end = time.time() + timeout
        while time.time() < end and not all(k in self.state for k in keys):
            time.sleep(0.05)


# ----------------------------------------------------------------- CLI

def cli(args):
    sb = Soundbar(SOUNDBAR_IP)
    sb.refresh()
    sb.wait_for("i_vol", "ai_func_list", "ai_eq_list", "i_woofer_level")
    if not sb.connected:
        sys.exit(f"Can't reach the soundbar at {SOUNDBAR_IP} (try: lg_soundbar.py find)")
    st = sb.state
    cmd = args[0].lower()
    arg = " ".join(args[1:])

    if cmd == "status":
        print(f"Name:    {st.get('s_user_name')}  ({SOUNDBAR_IP})")
        print(f"Power:   {'on' if st.get('b_powerstatus', True) else 'standby'}")
        print(f"Volume:  {st.get('i_vol')}{'  (muted)' if st.get('b_mute') else ''}")
        print(f"Input:   {name_of(temescal.functions, st.get('i_curr_func', -1))}")
        print(f"Signal:  {str(st.get('s_audio_source', '')).strip()}")
        print(f"Mode:    {name_of(temescal.equalisers, st.get('i_curr_eq', -1))}")
        print(f"Woofer:  {st.get('i_woofer_level')}")
        print(f"Night:   {st.get('b_night_time')}")
        print(f"Inputs:  {', '.join(name_of(temescal.functions, i) for i in st.get('ai_func_list', []))}")
        print(f"Modes:   {', '.join(name_of(temescal.equalisers, i) for i in st.get('ai_eq_list', []))}")
        return
    if cmd == "raw":
        print(json.dumps(st, indent=1))
        return
    if cmd == "vol":
        v = int(arg)
        if arg.startswith(("+", "-")):
            v = st.get("i_vol", 0) + v
        sb.call("set_volume", max(0, min(100, v)))
    elif cmd in ("mute", "unmute"):
        sb.call("set_mute", cmd == "mute")
    elif cmd == "togglemute":
        sb.call("set_mute", not st.get("b_mute"))
    elif cmd == "input":
        sb.call("set_func", _lookup(temescal.functions, st.get("ai_func_list", []), arg))
    elif cmd == "mode":
        sb.call("set_eq", _lookup(temescal.equalisers, st.get("ai_eq_list", []), arg))
    elif cmd == "night":
        sb.call("set_night_mode", arg.lower() in ("on", "1", "true"))
    elif cmd == "woofer":
        sb.call("set_woofer_level", int(arg))
    else:
        print(__doc__)
        return
    time.sleep(0.5)  # let the packet go out before the process exits
    print("ok")


def _lookup(names, allowed, text):
    t = text.lower()
    for i in allowed:
        if name_of(names, i).lower() == t:
            return i
    for i in allowed:
        if t in name_of(names, i).lower():
            return i
    sys.exit(f"Unknown '{text}'. Options: {', '.join(name_of(names, i) for i in allowed)}")


# ----------------------------------------------------------------- window

def build_window(root, sb, on_input=None):
    """Lay out the controls in `root`; returns apply(data) to refresh them."""
    from tkinter import ttk
    import tkinter as tk

    root.title("LG Soundbar")
    root.resizable(False, False)
    pad = {"padx": 10, "pady": 6}
    frm = ttk.Frame(root, padding=12)
    frm.grid()

    status = tk.StringVar(value=f"Connecting to {SOUNDBAR_IP}…")
    ttk.Label(frm, textvariable=status, font=("TkDefaultFont", 11, "bold")).grid(row=0, column=0, columnspan=3, sticky="w", **pad)

    # Volume
    ttk.Label(frm, text="Volume").grid(row=1, column=0, sticky="w", **pad)
    vol = tk.IntVar()
    vol_lbl = ttk.Label(frm, width=4)
    vol_lbl.grid(row=1, column=2)
    vol_scale = ttk.Scale(frm, from_=0, to=100, length=260, variable=vol,
                          command=lambda v: vol_lbl.config(text=str(int(float(v)))))
    vol_scale.grid(row=1, column=1, **pad)
    vol_scale.bind("<ButtonRelease-1>", lambda e: sb.call("set_volume", int(vol.get())))

    def nudge(d):
        v = max(0, min(100, int(vol.get()) + d))
        vol.set(v)
        vol_lbl.config(text=str(v))
        sb.call("set_volume", v)

    btns = ttk.Frame(frm)
    btns.grid(row=2, column=1, sticky="w", padx=10)
    ttk.Button(btns, text="− 2", width=6, command=lambda: nudge(-2)).pack(side="left")
    ttk.Button(btns, text="+ 2", width=6, command=lambda: nudge(+2)).pack(side="left", padx=6)
    mute = tk.BooleanVar()
    ttk.Checkbutton(btns, text="Mute", variable=mute,
                    command=lambda: sb.call("set_mute", mute.get())).pack(side="left", padx=10)
    root.bind("<MouseWheel>", lambda e: nudge(1 if e.delta > 0 else -1))
    root.bind("<Button-4>", lambda e: nudge(1))   # X11 scroll up
    root.bind("<Button-5>", lambda e: nudge(-1))  # X11 scroll down
    root.bind("<Up>", lambda e: nudge(1))
    root.bind("<Down>", lambda e: nudge(-1))
    root.bind("m", lambda e: (mute.set(not mute.get()), sb.call("set_mute", mute.get())))

    # Input / sound mode
    def combo(row, label, names, method):
        ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w", **pad)
        cb = ttk.Combobox(frm, state="readonly", width=30)
        cb.grid(row=row, column=1, sticky="w", **pad)
        cb.codes = []
        cb.names = names
        cb.bind("<<ComboboxSelected>>", lambda e: sb.call(method, cb.codes[cb.current()]))
        return cb

    inp = combo(3, "Input", temescal.functions, "set_func")
    if on_input:
        inp.bind("<<ComboboxSelected>>", lambda e: on_input(inp.codes[inp.current()]))
    ttk.Button(frm, text="HDMI", width=6, command=lambda: sb.call("set_func", HDMI_INPUT)).grid(row=3, column=2)
    mode = combo(4, "Sound mode", temescal.equalisers, "set_eq")

    # Woofer
    ttk.Label(frm, text="Subwoofer").grid(row=5, column=0, sticky="w", **pad)
    woof = tk.IntVar()
    woof_lbl = ttk.Label(frm, width=4)
    woof_lbl.grid(row=5, column=2)
    woof_scale = ttk.Scale(frm, from_=-15, to=6, length=260, variable=woof,
                           command=lambda v: woof_lbl.config(text=str(int(float(v)))))
    woof_scale.grid(row=5, column=1, **pad)
    woof_scale.bind("<ButtonRelease-1>", lambda e: sb.call("set_woofer_level", int(woof.get())))

    # Toggles
    tog = ttk.Frame(frm)
    tog.grid(row=6, column=1, sticky="w", padx=10, pady=8)
    night = tk.BooleanVar()
    avc = tk.BooleanVar()
    drc = tk.BooleanVar()
    ttk.Checkbutton(tog, text="Night mode", variable=night,
                    command=lambda: sb.call("set_night_mode", night.get())).pack(side="left")
    ttk.Checkbutton(tog, text="Auto volume", variable=avc,
                    command=lambda: sb.call("set_avc", avc.get())).pack(side="left", padx=10)
    ttk.Checkbutton(tog, text="DRC", variable=drc,
                    command=lambda: sb.call("set_drc", drc.get())).pack(side="left")

    ttk.Button(frm, text="Refresh", command=sb.refresh).grid(row=7, column=2, sticky="e", **pad)
    hint = "Wheel / ↑↓ = volume, M = mute" + (", Ctrl+Alt+H = HDMI (tray)" if IS_WIN else "")
    ttk.Label(frm, text=hint, foreground="gray").grid(row=7, column=0, columnspan=2, sticky="w", **pad)

    def fill_combo(cb, codes, current):
        if codes:
            cb.codes = list(codes)
            cb["values"] = [name_of(cb.names, i) for i in cb.codes]
        if current in cb.codes:
            cb.current(cb.codes.index(current))

    def apply(d):
        if "i_vol" in d:
            vol.set(d["i_vol"]); vol_lbl.config(text=str(d["i_vol"]))
        if "b_mute" in d:
            mute.set(d["b_mute"])
        if "ai_func_list" in d or "i_curr_func" in d:
            fill_combo(inp, d.get("ai_func_list"), sb.state.get("i_curr_func"))
        if "ai_eq_list" in d or "i_curr_eq" in d:
            fill_combo(mode, d.get("ai_eq_list"), sb.state.get("i_curr_eq"))
        if "i_woofer_level" in d:
            lo = d.get("i_woofer_min", -15)
            hi = max(d.get("i_woofer_max", 6), d["i_woofer_level"])
            woof_scale.config(from_=lo, to=hi)
            woof.set(d["i_woofer_level"]); woof_lbl.config(text=str(d["i_woofer_level"]))
        if "b_night_time" in d:
            night.set(d["b_night_time"])
        if "b_auto_vol" in d:
            avc.set(d["b_auto_vol"])
        if "b_drc" in d:
            drc.set(d["b_drc"])
        if not sb.connected:
            status.set(f"Can't reach soundbar at {SOUNDBAR_IP}")
        else:
            name = sb.state.get("s_user_name", "Soundbar")
            power = "on" if sb.state.get("b_powerstatus", True) else "standby"
            status.set(f"{name}  ·  {SOUNDBAR_IP}  ·  {power}")

    return apply


def gui():
    import tkinter as tk

    updates = queue.Queue()
    sb = Soundbar(SOUNDBAR_IP, on_update=updates.put)
    root = tk.Tk()
    apply = build_window(root, sb)

    def poll():
        while not updates.empty():
            apply(updates.get())
        root.after(100, poll)

    sb.refresh()
    poll()
    root.mainloop()


# ----------------------------------------------------------------- platform helpers

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x0312
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


def hotkey_loop(bindings, on_fail):
    """Windows only. bindings: list of (modifiers, virtual_key, label, action). Runs forever."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    for i, (mods, vk, label, _) in enumerate(bindings, 1):
        if not user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
            on_fail(label)
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY and 1 <= msg.wParam <= len(bindings):
            bindings[msg.wParam - 1][3]()


def single_instance(name="LGSoundbarTray"):
    """Return True if no other tray instance is running (keeps the lock for the process lifetime)."""
    global _instance_lock
    if IS_WIN:
        import ctypes
        _instance_lock = ctypes.windll.kernel32.CreateMutexW(None, False, name)
        return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    import fcntl
    _instance_lock = open(os.path.join(APP_DIR, ".tray.lock"), "w")
    try:
        fcntl.flock(_instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _first_cmd(*candidates):
    from shutil import which
    for c in candidates:
        if which(c[0]):
            return c
    return None


class KeepAlive:
    """Loops a near-silent sound on the default output so the OS never stops
    the HDMI audio stream (which makes the soundbar think the input went away)."""

    def __init__(self):
        self.running = False
        self._proc = None

    def _make_wav(self):
        import random
        import struct
        import wave

        if os.path.exists(KEEPALIVE_WAV):
            return
        rate = 48000
        rnd = random.Random(1)
        # +/-1 LSB of 16-bit dither: about -90 dBFS, inaudible but not digital zero
        frames = b"".join(struct.pack("<hh", rnd.choice((-1, 0, 1)), rnd.choice((-1, 0, 1)))
                          for _ in range(rate * 2))
        with wave.open(KEEPALIVE_WAV, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(frames)

    def start(self):
        self._make_wav()
        self.running = True
        if IS_WIN:
            import winsound
            winsound.PlaySound(KEEPALIVE_WAV, winsound.SND_FILENAME | winsound.SND_ASYNC
                               | winsound.SND_LOOP | winsound.SND_NODEFAULT)
            return
        player = _first_cmd(["afplay"], ["paplay"], ["pw-play"], ["aplay", "-q"])
        if not player:
            log("keep-alive: no audio player found (afplay/paplay/pw-play/aplay)")
            self.running = False
            return

        def loop():
            while self.running:
                self._proc = subprocess.Popen(player + [KEEPALIVE_WAV],
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.wait()

        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self.running = False
        if IS_WIN:
            import winsound
            winsound.PlaySound(None, 0)
        elif self._proc and self._proc.poll() is None:
            self._proc.terminate()


class StayAwake:
    """Stops the computer sleeping or blanking its screens while enabled.
    (An HDMI-connected soundbar is a 'display' to the GPU, so screen-off cuts its audio.)"""

    def __init__(self):
        self._proc = None

    def set(self, on):
        if IS_WIN:
            import ctypes
            flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
            return
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            self._proc = None
        if not on:
            return
        cmd = (["caffeinate", "-d", "-i"] if IS_MAC else
               _first_cmd(["systemd-inhibit", "--what=idle:sleep", "--who=lg_soundbar",
                           "--why=Soundbar on", "sleep", "infinity"]))
        if cmd:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            log("stay-awake: no inhibitor available (caffeinate/systemd-inhibit)")


def tray_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 22, 62, 42), radius=6, fill=(40, 40, 46), outline=(220, 220, 230), width=2)
    for x in (12, 22, 32, 42, 52):
        d.ellipse((x - 3, 29, x + 3, 35), fill=(165, 0, 52))
    return img


# ----------------------------------------------------------------- tray

def tray():
    import tkinter as tk
    import pystray

    if not single_instance():
        return

    def thread_errors(args):
        # temescal's listener dies whenever the bar drops off the network (standby, Wi-Fi blip);
        # the worker reconnects, so skip the traceback.
        if args.thread is not None and "listen" in args.thread.name and isinstance(args.exc_value, OSError):
            return
        threading.__excepthook__(args)

    threading.excepthook = thread_errors

    updates = queue.Queue()  # soundbar state -> UI thread
    ui = queue.Queue()       # actions from tray/hotkey threads -> UI thread
    icon = None

    def on_update(data):
        updates.put(data)
        if icon is None:
            return
        st = sb.state
        if not sb.connected:
            icon.title = f"LG Soundbar – offline ({SOUNDBAR_IP})"
        else:
            vol = "muted" if st.get("b_mute") else f"vol {st.get('i_vol', '?')}"
            icon.title = f"LG Soundbar – {name_of(temescal.functions, st.get('i_curr_func', -1))}, {vol}"
        if {"ai_func_list", "i_curr_func", "b_mute"} & data.keys():
            try:
                icon.update_menu()
            except Exception as e:  # never let a menu problem kill the soundbar listener
                log(f"menu update failed: {e!r}")

    sb = Soundbar(SOUNDBAR_IP, on_update=on_update)

    root = tk.Tk()
    apply = build_window(root, sb, on_input=lambda c: pick_input(c))
    root.withdraw()
    root.protocol("WM_DELETE_WINDOW", root.withdraw)

    def show():
        sb.refresh()
        root.deiconify()
        root.lift()
        root.focus_force()

    def hdmi():
        sb.call("set_func", HDMI_INPUT)

    def vol_step(d):
        sb.call("set_volume", max(0, min(100, sb.state.get("i_vol", 0) + d)))

    settings = load_settings()
    keepalive = KeepAlive()
    stay_awake = StayAwake()

    def set_option(key, value):
        settings[key] = value
        save_settings(settings)
        log(f"option {key} = {value}")
        if key == "keep_alive":
            keepalive.start() if value else keepalive.stop()
        icon.update_menu()

    def pick_input(code):
        if code != HDMI_INPUT and settings["keep_hdmi"]:
            set_option("keep_hdmi", False)  # otherwise the watchdog would switch straight back
            icon.notify("\"Keep on HDMI\" turned off so this input sticks.", "LG Soundbar")
        sb.call("set_func", code)

    def input_item(code):
        # pystray wants actions taking 0-2 args, so bind `code` via a closure
        return pystray.MenuItem(
            name_of(temescal.functions, code),
            lambda: pick_input(code),
            checked=lambda _m: sb.state.get("i_curr_func") == code,
            radio=True)

    def input_items():
        return [input_item(c) for c in sb.state.get("ai_func_list", [HDMI_INPUT])]

    menu = pystray.Menu(
        pystray.MenuItem("Open controls", lambda: ui.put(show), default=True),
        pystray.MenuItem("HDMI In\tCtrl+Alt+H" if IS_WIN else "HDMI In", hdmi),
        pystray.MenuItem("Input", pystray.Menu(input_items)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Volume +5", lambda: vol_step(5)),
        pystray.MenuItem("Volume −5", lambda: vol_step(-5)),
        pystray.MenuItem("Mute", lambda: sb.call("set_mute", not sb.state.get("b_mute")),
                         checked=lambda _m: bool(sb.state.get("b_mute"))),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Keep HDMI awake (silent signal)",
                         lambda: set_option("keep_alive", not settings["keep_alive"]),
                         checked=lambda _m: settings["keep_alive"]),
        pystray.MenuItem("Keep PC && screens awake while soundbar is on",
                         lambda: set_option("keep_awake", not settings["keep_awake"]),
                         checked=lambda _m: settings["keep_awake"]),
        pystray.MenuItem("Keep on HDMI",
                         lambda: set_option("keep_hdmi", not settings["keep_hdmi"]),
                         checked=lambda _m: settings["keep_hdmi"]),
        pystray.MenuItem("Open event log", lambda: open_file(LOG_FILE) if os.path.exists(LOG_FILE) else None),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", lambda: ui.put("quit")),
    )
    icon = pystray.Icon("lg_soundbar", tray_image(), "LG Soundbar", menu)

    if IS_WIN:
        hotkeys = [(MOD_CONTROL | MOD_ALT, ord("H"), "Ctrl+Alt+H", hdmi)]
        threading.Thread(
            target=hotkey_loop, daemon=True,
            args=(hotkeys, lambda label: icon.notify(f"{label} is already used by another app", "LG Soundbar")),
        ).start()

    watched = {"b_powerstatus": "power", "i_curr_func": "input", "s_audio_source": "signal"}
    seen = {}
    was_connected = None
    off_hdmi_since = None
    last_refresh = last_fix = 0
    awake = False

    def describe(key, value):
        if key == "i_curr_func":
            return name_of(temescal.functions, value)
        if key == "b_powerstatus":
            return "on" if value else "standby"
        return str(value).strip() or "(none)"

    def poll():
        nonlocal last_refresh, last_fix, off_hdmi_since, was_connected, awake
        while not updates.empty():
            data = updates.get()
            apply(data)
            for key, label in watched.items():
                if key in data and seen.get(key) != data[key]:
                    if key in seen:
                        log(f"{label}: {describe(key, seen[key])} -> {describe(key, data[key])}")
                    seen[key] = data[key]
        if sb.connected != was_connected and (sb.connected or sb.attempted):
            log("connected to soundbar" if sb.connected else f"can't reach soundbar at {SOUNDBAR_IP}")
            was_connected = sb.connected
        while not ui.empty():
            job = ui.get()
            if job == "quit":
                keepalive.stop()
                stay_awake.set(False)
                icon.stop()
                root.destroy()
                return
            job()

        # Watchdog: if the bar is on but has wandered off HDMI, put it back.
        st, now = sb.state, time.time()
        off_hdmi = (settings["keep_hdmi"] and sb.connected and st.get("b_powerstatus", True)
                    and "i_curr_func" in st and st["i_curr_func"] != HDMI_INPUT)
        if not off_hdmi:
            off_hdmi_since = None
        elif off_hdmi_since is None:
            off_hdmi_since = now
        elif now - off_hdmi_since > 3 and now - last_fix > 15:
            last_fix = now
            log(f"watchdog: input was {describe('i_curr_func', st['i_curr_func'])}, switching back to HDMI")
            hdmi()
            sb.call("get_info")

        # The soundbar is an HDMI display to the GPU: when the screens turn off or the
        # computer sleeps, it stops getting audio. Block both while the bar is on.
        want_awake = bool(settings["keep_awake"] and sb.connected and st.get("b_powerstatus"))
        if want_awake != awake:
            awake = want_awake
            stay_awake.set(awake)
            log("keeping PC and screens awake (soundbar on)" if awake else "normal sleep / screen-off allowed")

        if now - last_refresh > 10:  # keep state fresh and notice dropped connections
            last_refresh = now
            sb.refresh()
        root.after(100, poll)

    log("tray app started")
    if settings["keep_alive"]:
        keepalive.start()
    icon.run_detached()
    poll()
    root.mainloop()


if __name__ == "__main__":
    cli_ip = None
    if len(sys.argv) > 2 and sys.argv[1] == "--ip":
        cli_ip = sys.argv[2]
        sys.argv[1:3] = []
    cmd = sys.argv[1] if len(sys.argv) > 1 else None

    if cmd == "find":
        print(find_soundbar() or "not found")
        sys.exit()
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        sys.exit()

    SOUNDBAR_IP = resolve_ip(cli_ip)
    if cmd == "tray":
        if sys.stderr is None:  # pythonw has no console: keep crash tracebacks in a file
            sys.stderr = open(ERROR_LOG, "a", buffering=1, encoding="utf-8")
        try:
            tray()
        except BaseException as e:
            log(f"tray app crashed: {e!r} (see error.log)")
            raise
        log("tray app exited")
    elif cmd:
        cli(sys.argv[1:])
    else:
        gui()
