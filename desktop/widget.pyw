# AI利用枠 デスクトップウィジェット（Claude Code / Codex 3ウィンドウ分割版）
import json, os, sys, base64, ctypes, math, subprocess, threading, time, datetime as dt, webbrowser, tkinter as tk
from ctypes import wintypes
from tkinter import font as tkfont

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data", "usage.json")
STATE = os.path.join(os.environ.get("LOCALAPPDATA", HERE), "ai-usage-dashboard")
POS = os.path.join(STATE, "widget.json")
NOTIFIED = os.path.join(STATE, "notified.json")
NOTIFY_MAX_AGE = 6 * 3600  # スリープ等で遅れた通知はこの秒数以内なら出す
JST = dt.timezone(dt.timedelta(hours=9))
DM = "#c9ced8"
BG_ALPHA = 0.85  # 常に黒色で15%透過（濃さ0.85）
BG_ALPHA_DARK = 0.85
BG_ALPHA_LIGHT = 0.85
LUM_TO_LIGHT = 0.6
LUM_TO_DARK = 0.45
SAMPLE_MS = 3000
KEY = "#010203"  # 透明にする色（他では使わない）
HALO = "#000000"
BG, FG, MUTED, LINE, TRACK = "#000000", "#e8eaf0", "#9aa1ae", "#3a3f4b", "#4b5060"
PACE_OK, PACE_WARN, PACE_BAD = "#22c55e", "#eab308", "#ef4444"
SERVICES = [("claude", "Claude Code"), ("codex", "Codex"), ("antigravity", "Antigravity")]
AGY_STEP = 20  # Antigravity はモデルごとに3本並ぶので行間を詰める
WINS = [("five_hour", "5h"), ("today", "今日"), ("weekly", "1w")]
PAD = 4
MARGIN = 4
HELP_URL = "https://kimiharu-kitatani.github.io/ai-usage-dashboard/help.html"

class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

def work_area(hwnd):
    """ウィジェットがあるモニターの作業領域（タスクバーを除く）"""
    try:
        u = ctypes.windll.user32
        mon = u.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
        if u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r, m = mi.rcWork, mi.rcMonitor
            return r.left, r.top, r.right, r.bottom, m.right - m.left
        r = wintypes.RECT(); u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, r.right, r.bottom, u.GetSystemMetrics(0)
    except Exception:
        return None

def color(rem):
    return TRACK if rem is None else "#3b82f6" if rem >= 50 else "#eab308" if rem >= 20 else "#ef4444"

def todt(v):
    if not v: return None
    try: return dt.datetime.fromisoformat(str(v)).astimezone(JST)
    except Exception: return None

def fmt(d): return d.strftime("%m/%d %H:%M") if d else "不明"

def left(d):
    if not d: return ""
    s = int((d - dt.datetime.now(JST)).total_seconds())
    if s <= 0: return "リセット済み"
    day, s = divmod(s, 86400); h, s = divmod(s, 3600); m = s // 60
    return "あと" + (f"{day}日" if day else "") + (f"{h}時間" if day or h else "") + f"{m}分"

def short_left(d):
    """1行表示用の残り時間（1日未満 h:mm、以上 Nd）"""
    if not d: return ""
    s = int((d - dt.datetime.now(JST)).total_seconds())
    if s <= 0: return "0:00"
    if s >= 86400: return f"{s // 86400}d"
    return f"{s // 3600}:{s % 3600 // 60:02d}"

def rem_color(rem):
    """残量%の色（電池と同じ閾値: >=50緑 / 20-50黄 / <20赤）"""
    if rem is None: return MUTED
    if rem >= 50: return PACE_OK
    if rem >= 20: return PACE_WARN
    return PACE_BAD

def weekly_color(today, weekly_rem):
    """
    週間表示の色:
    今日使える枠（1日分）の残り具合で判定
    - 今日の分が 50% 以上: 青色 (#3b82f6)
    - 今日の分が 50% 未満（>0%）: 黄色 (#eab308)
    - 今日の分を使い切り（<=0%）: 赤色 (#ef4444)
    """
    if weekly_rem is None:
        return MUTED
    if not today or today.get("unknown"):
        return "#3b82f6" if weekly_rem >= 50 else "#eab308" if weekly_rem >= 20 else "#ef4444"
    pct = today.get("shown", 0.0)
    if pct >= 50.0:
        return "#3b82f6"  # 今日の分が50%以上なら青色表示
    elif pct > 0.0:
        return "#eab308"  # 今日の分が50%未満なら黄色表示
    else:
        return "#ef4444"  # 今日の枠を使い切っている場合は赤色表示

def numeric_percent(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and 0 <= value <= 100 else None
    except (TypeError, ValueError):
        return None

def remaining_window(window, now=None):
    window = window or {}
    now = now or dt.datetime.now(JST)
    used = numeric_percent(window.get("used_percent"))
    reset = todt(window.get("resets_at"))
    if used is None or (reset is not None and now >= reset):
        return None
    return 100.0 - used

def export_browser_data(data, destination=None):
    """file://用に公開表示項目だけを書き出す。認証/エラー詳細は含めない。"""
    if not isinstance(data, dict):
        return
    payload = {"fetched_at": data.get("fetched_at"), "services": {}}
    for key in ("claude", "codex"):
        raw = (data.get("services") or {}).get(key) or {}
        service = {"as_of": raw.get("as_of")}
        for name in ("five_hour", "weekly"):
            window = raw.get(name) or {}
            service[name] = {"used_percent": numeric_percent(window.get("used_percent")),
                             "resets_at": window.get("resets_at")}
        for name in ("reset_count", "reset_count_expires_at"):
            if name in raw: service[name] = raw[name]
        payload["services"][key] = service
    agy_raw = (data.get("services") or {}).get("antigravity")
    if isinstance(agy_raw, dict):
        payload["services"]["antigravity"] = {
            "as_of": agy_raw.get("as_of"),
            "current_model": agy_raw.get("current_model"),
            "totals": agy_raw.get("totals"),
            "models": agy_raw.get("models") or [],
        }
    destination = destination or os.path.join(os.path.dirname(DATA), "usage-local.js")
    text = "window.AI_USAGE_LOCAL = " + json.dumps(payload, ensure_ascii=True, allow_nan=False) + ";\n"
    temporary = destination + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(temporary, destination)

def today_quota(five, weekly, day_track=None, now=None):
    """週リセットの時刻を境界に日割り累積。5時間枠とは独立。"""
    weekly = weekly or {}
    used = numeric_percent(weekly.get("used_percent"))
    reset = todt(weekly.get("resets_at"))
    now = now or dt.datetime.now(JST)
    if used is None or reset is None:
        return {"unknown": True}
    start = reset - dt.timedelta(days=7)
    if not start <= now < reset:
        return {"unknown": True}
    day = int((now - start).total_seconds() // 86400) + 1
    allowance = day * 100.0 / 7
    remaining = max(0.0, allowance - used)
    percent = round(remaining * 7, 1)
    return {"unknown": False, "no_quota": False, "shown": percent,
            "label": "今日使える分", "tag": "今日", "color": rem_color(percent),
            "week_allowed": allowance, "day": day, "remain_pct": percent,
            "remain_today": remaining, "carry": percent > 100,
            "next_day": min(reset, start + dt.timedelta(days=day))}

def today_line(tr):
    if tr.get("unknown"):
        return "今日使える分 不明"
    return (f"週{tr['day']}日目・累積上限{tr['week_allowed']:.1f}%・"
            f"残り{tr['remain_today']:.1f}%（週全体比） / 1日分=100/7%" +
            ("・持ち越しあり（バー上限100%）" if tr["carry"] else ""))

def toast(title, body):
    """Windows のトースト通知（PowerShell の WinRT API。追加インストール不要）"""
    def q(t): return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&apos;").replace('"', "&quot;")
    xml = f"<toast><visual><binding template='ToastGeneric'><text>{q(title)}</text><text>{q(body)}</text></binding></visual></toast>"
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
          "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml('" + xml.replace("'", "''") + "');"
          "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                         creationflags=0x08000000, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception: pass

def ago(d):
    if not d: return ""
    m = int((dt.datetime.now(JST) - d).total_seconds() // 60)
    return f"{m}分前" if m < 60 else f"{m // 60}時間{m % 60}分前" if m < 1440 else f"{m // 1440}日前"


def agy_color(name):
    """Web版 agyModelColor と同じモデル色"""
    if "Claude" in name: return "#d97757"
    if "Argon" in name or "Pro" in name: return "#8b5cf6"
    return "#3b82f6" if "Gemini" in name else "#64748b"

def agy_models(data):
    a = ((data or {}).get("services") or {}).get("antigravity") or {}
    return a, [m for m in (a.get("models") or []) if isinstance(m, dict) and "Claude" not in str(m.get("name") or "")]

def fmt_tok(n):
    n = n or 0
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)

class ServiceWidget:
    def __init__(self, app, key, name):
        self.app = app
        self.key = key
        self.name = name

        # Tkウィンドウ初期化（単一ウィンドウ・黒背景・15%透過）
        self.r = tk.Toplevel(self.app.root)
        self.r.overrideredirect(True)
        self.r.attributes("-topmost", True)
        self.r.configure(bg="#000000")
        try:
            self.r.attributes("-alpha", 0.85)
        except Exception:
            pass

        self.f = tkfont.Font(family="Yu Gothic UI", size=9, weight="bold")
        self.fs = tkfont.Font(family="Yu Gothic UI", size=8)
        self.ft = tkfont.Font(family="Yu Gothic UI", size=10, weight="bold")
        self.fd = tkfont.Font(family="Yu Gothic UI", size=11)
        self.fdb = tkfont.Font(family="Yu Gothic UI", size=11, weight="bold")

        self.row_w, self.row_h = 246, 116
        self.c = tk.Canvas(self.r, bg="#000000", highlightthickness=1, highlightbackground="#333333", bd=0)
        self.c.pack()

        self.detail = False
        self.tip = None
        self.hidden_timer_id = None

        for wdg in [self.c]:
            wdg.bind("<ButtonPress-1>", self.start)
            wdg.bind("<B1-Motion>", self.move)
            wdg.bind("<ButtonRelease-1>", self.save_pos)
            wdg.bind("<Double-Button-1>", lambda e: self.toggle())

        # configure

        # コンテキストメニュー
        self.m = tk.Menu(self.r, tearoff=0)
        self.m.add_command(label="詳細", command=self.toggle)
        self.m.add_command(label="バラバラに表示" if key == "all" else "まとめて表示", command=self.app.switch_mode)
        self.m.add_command(label="更新", command=self.app.refresh)
        self.m.add_command(label="15分非表示", command=self.hide_15m)
        self.m.add_command(label="リセットまで非表示", command=self.hide_until_reset)
        self.m.add_separator()
        self.m.add_command(label="閉じる", command=self.close)
        self.r.protocol("WM_DELETE_WINDOW", self.close)
        self.c.bind("<Button-3>", lambda e: self.m.tk_popup(e.x_root, e.y_root))
        # self.bgw removed

        for k, d in (("<Left>", (-1, 0)), ("<Right>", (1, 0)), ("<Up>", (0, -1)), ("<Down>", (0, 1))):
            self.r.bind(k, lambda e, d=d: self.snap(*d))
            # bgw snap removed

        self.first = False
        pos_info = self.app.load_pos(self.key)
        if pos_info:
            self.r.geometry(f"+{int(pos_info['x'])}+{int(pos_info['y'])}")
        else:
            self.first = True
            self.r.geometry("+0+0")
            try:
                self.r.attributes("-alpha", 0.0)
            except Exception:
                pass

        self.draw()
        self.r.after(300, self.r.focus_force)
        self.r.after(500, self.keep_bg)

    def hwnd(self):
        try:
            return ctypes.windll.user32.GetAncestor(self.r.winfo_id(), 2) or self.r.winfo_id()
        except Exception:
            return self.r.winfo_id()

    def snap(self, dx, dy):
        wa = work_area(self.hwnd())
        if not wa: return
        L, T, R, B, mw = wa
        k = self.r.winfo_screenwidth() / mw if mw else 1.0
        if abs(k - 1) > 0.02:
            L, T, R, B = (round(v * k) for v in (L, T, R, B))
        self.r.update_idletasks()
        w, h = self.r.winfo_width(), self.r.winfo_height()
        x, y = self.r.winfo_x(), self.r.winfo_y()
        def nxt(cur, lo, hi, size, d):
            stops = [lo + MARGIN, lo + (hi - lo - size) // 2, hi - size - MARGIN]
            c = [s for s in stops if (s < cur - 1 if d < 0 else s > cur + 1)]
            return (max(c) if d < 0 else min(c)) if c else cur
        if dx: x = nxt(x, L, R, w, dx)
        if dy: y = nxt(y, T, B, h, dy)
        self.home = None
        self.r.geometry(f"+{x}+{y}")
        self.save_pos(xy=(x, y))

    def sync_bg(self):
        pass

    def sample_lum(self):
        try:
            u, g = ctypes.windll.user32, ctypes.windll.gdi32
            scale = 1.0
            try:
                hwnd = self.r.winfo_id()
                hwnd = u.GetParent(hwnd) or hwnd
                dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
                if dpi: scale = dpi / 96.0
            except Exception:
                try: scale = float(ctypes.windll.shcore.GetScaleFactorForDevice(0)) / 100.0
                except Exception: scale = 1.0
            x = int(self.r.winfo_x() * scale)
            y = int(self.r.winfo_y() * scale)
            w = int(self.row_w * scale)
            h = int(self.row_h * scale)
            vx = u.GetSystemMetrics(76)
            vy = u.GetSystemMetrics(77)
            vw = u.GetSystemMetrics(78)
            vh = u.GetSystemMetrics(79)
            pad = max(4, int(6 * scale))
            pts = []
            for i in range(1, 6):
                px = x + w * i // 6
                pts += [(px, y - pad), (px, y + h + pad)]
            pts += [(x - pad, y + h // 2), (x + w + pad, y + h // 2)]
            dc = u.GetDC(0); vals = []
            for px, py in pts:
                if vx <= px < vx + vw and vy <= py < vy + vh:
                    c = g.GetPixel(dc, px, py)
                    if c != 0xFFFFFFFF:
                        r, gg, b = c & 255, (c >> 8) & 255, (c >> 16) & 255
                        vals.append((0.2126 * r + 0.7152 * gg + 0.0722 * b) / 255)
            u.ReleaseDC(0, dc)
            return sum(vals) / len(vals) if vals else None
        except Exception:
            return None

    def adapt_bg(self):
        pass

    def adapt_once(self):
        pass

    def keep_bg(self):
        if not self.r.winfo_exists(): return
        self.sync_bg()
        self.r.after(1500, self.keep_bg)

    def start(self, e):
        self.r.focus_force()
        self.sync_bg()
        self.dx = e.x_root - self.r.winfo_x()
        self.dy = e.y_root - self.r.winfo_y()

    def move(self, e):
        self.home = None
        self.r.geometry(f"+{e.x_root - self.dx}+{e.y_root - self.dy}")
        self.sync_bg()

    def save_pos(self, e=None, xy=None):
        try:
            home = getattr(self, "home", None)
            x, y = xy or (home[:2] if home else (self.r.winfo_x(), self.r.winfo_y()))
            self.r.after(300, self.adapt_once)
            self.app.save_pos(self.key, x, y, self.r.winfo_width(), self.r.winfo_height())
        except Exception:
            pass

    def toggle(self):
        self.r.update_idletasks()
        x, y, w, h = self.r.winfo_x(), self.r.winfo_y(), self.r.winfo_width(), self.r.winfo_height()
        if not self.detail:
            wa = work_area(self.hwnd())
            ar = ab = False
            if wa:
                ar = x + w >= wa[2] - MARGIN - 2 or x + w / 2 > (wa[0] + wa[2]) / 2
                ab = y + h >= wa[3] - MARGIN - 2 or y + h / 2 > (wa[1] + wa[3]) / 2
            self.home = (x, y, w, h, ar, ab)
        self.detail = not self.detail
        self.draw()

    def icon(self, key, x, y):
        c = self.c; cx, cy = x + 7, y + 7
        if key == "claude":
            for a in range(0, 180, 30):
                r = math.radians(a); dx, dy = 6.5 * math.cos(r), 6.5 * math.sin(r)
                c.create_line(cx - dx, cy - dy, cx + dx, cy + dy, fill="#D97757", width=2, capstyle="round")
        elif key == "antigravity":
            c.create_rectangle(x, y, x + 14, y + 14, fill="#2563eb", outline="#2563eb")
            c.create_text(cx, cy, text="A", font=self.fs, fill="#ffffff")
        else:
            c.create_rectangle(x, y, x + 14, y + 14, fill="#000000", outline="#6b7280")
            c.create_line(x + 3, y + 4, x + 6, y + 7, x + 3, y + 10, fill="#ffffff", width=1.6)
            c.create_line(x + 7.5, y + 10.5, x + 11, y + 10.5, fill="#ffffff", width=1.6)
        return x + 14

    def text(self, x, y, s, fnt=None, fill=FG):
        fnt = fnt or self.f
        if getattr(self, "_halo", False):
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                self.c.create_text(x + ox, y + oy, text=s, anchor="w", font=fnt, fill=HALO)
        self.c.create_text(x, y, text=s, anchor="w", font=fnt, fill=fill)
        return x + fnt.measure(s)

    def _bars(self, service, x, y0, step, agy=False):
        """小表示の 5h / 今日 / 1w の3本バー"""
        c = self.c
        today = today_quota(service.get("five_hour"), service.get("weekly"))
        for row, (window, label) in enumerate(WINS):
            rem = (None if today.get("unknown") else today["shown"]) if window == "today" else remaining_window(service.get(window))
            cy = y0 + row * step
            self.text(x, cy, label, self.fs, DM)
            bx, bw, bh = x + 36, 100, 12
            c.create_rectangle(bx, cy - bh/2, bx+bw, cy+bh/2, outline=DM, dash=(2,2) if rem is None else None)

            # 色決定
            if window == "weekly":
                bar_col = weekly_color(today, rem)
            elif window == "today":
                bar_col = rem_color(rem)
            else:
                bar_col = rem_color(rem)

            if rem is not None and rem > 0:
                c.create_rectangle(bx+1, cy-bh/2+1, bx+1+(bw-2)*min(100,rem)/100, cy+bh/2-1, fill=bar_col, width=0)
            if window == "weekly":
                for day in range(1, 7):
                    tx = bx + bw * day / 7
                    c.create_line(tx, cy-bh/2+1, tx, cy+bh/2-1, fill="#0f172a", width=1, tags="weekly-separator")
                    c.create_line(tx, cy-bh/2+1, tx, cy+bh/2-1, fill="#f8fafc", width=1, dash=(2,2), tags="weekly-separator")
            if window == "weekly" and not today.get("unknown"):
                px = bx + bw * (100 - today["week_allowed"]) / 100
                c.create_line(px, cy-bh/2-2, px, cy+bh/2+2, fill="#facc15", width=2, tags="daily-limit")
            text = "不明" if rem is None else f"{rem:g}%" + (" 持越" if rem > 100 else "")
            if agy:
                reset = todt((service.get("today" if window == "today" else window) or {}).get("resets_at"))
                if window != "today" and rem == 0:
                    text, bar_col = f"0% 使切 ↻{short_left(reset)}", PACE_BAD
                elif window == "five_hour" and rem is None and remaining_window(service.get("weekly")) == 0:
                    text, bar_col = "週枠切れ", MUTED
            self.text(bx+bw+6, cy, text, self.fs, bar_col)

    def _detail_rows(self, key, service, tr, x0, c1, c2, yy, LH, width):
        """詳細表示の 5h / 今日 / 1w の行"""
        c, fd, fdb = self.c, self.fd, self.fdb
        for wk, wl in WINS:
            w = service.get(wk) or {}; u = w.get("used_percent"); d = todt(w.get("resets_at"))
            if wk == "today":
                rem = None if tr.get("unknown") else tr["shown"]
                d = tr.get("next_day")
            else:
                rem = remaining_window(w)
            cy = yy + LH // 2
            self.text(x0 + 8, cy, wl, fdb, DM)

            if wk == "weekly":
                cur_col = weekly_color(tr, rem)
            elif wk == "today":
                cur_col = color(rem)
            else:
                cur_col = color(rem)

            bx = c1
            bw, bh = 48, 10
            c.create_rectangle(bx, cy - bh / 2, bx + bw, cy + bh / 2, outline="#d0d4dc",
                               dash=(2, 2) if rem is None else None)
            c.create_rectangle(bx + bw + 1, cy - 2, bx + bw + 3, cy + 2, fill="#d0d4dc", outline="#d0d4dc")
            if rem:
                c.create_rectangle(bx + 2, cy - bh / 2 + 2, bx + 2 + (bw - 3) * min(100, rem) / 100,
                                   cy + bh / 2 - 1, fill=cur_col, width=0)
            if wk == "weekly":
                for di in range(1, 7):
                    tx = bx + bw * di / 7
                    c.create_line(tx, cy - bh / 2 + 1, tx, cy + bh / 2 - 1, fill="#0f172a", width=1, tags="weekly-separator")
                    c.create_line(tx, cy - bh / 2 + 1, tx, cy + bh / 2 - 1, fill="#f8fafc", width=1, dash=(2,2), tags="weekly-separator")
                wa = tr.get("week_allowed")
                if wa is not None:
                    px = bx + bw * (100 - min(100.0, max(0.0, wa))) / 100.0
                    c.create_line(px, cy - bh / 2 - 1, px, cy + bh / 2 + 1, fill="#facc15", width=2, tags="daily-limit")
            rem_txt = "不明" if rem is None else f"残り{rem:g}%" + (" 持越" if rem > 100 else "")
            exhausted = key == "antigravity" and wk != "today" and rem == 0
            if exhausted:
                rem_txt, cur_col = "残り0% 使切", PACE_BAD
            end = self.text(bx + bw + 8, cy, rem_txt, fdb, DM if rem is None else cur_col)
            rt = (f"{'日次加算' if wk == 'today' else 'リセット'} {fmt(d)}（{left(d)}）" if d else "リセット 不明")
            if (key == "antigravity" and wk == "five_hour" and rem is None
                    and remaining_window(service.get("weekly")) == 0):
                rt = "週枠リセット待ち"
            width = max(width, self.text(max(c2 + 30, end + 8), cy, rt, fd) + PAD + 10); yy += LH
        return yy, width

    def keys(self):
        return [k for k, _ in SERVICES] if self.key == "all" else [self.key]

    def _title(self, key, top):
        self.icon(key, PAD + 4, top + PAD + 5)
        self.text(PAD + 24, top + PAD + 12, dict(SERVICES)[key], self.f)

    def _summary(self, key, top, width):
        """小表示の1サービス分。使った高さを返す"""
        c = self.c; x = PAD + 4
        self._title(key, top)
        if key != "antigravity":
            svcs = (self.app.data or {}).get("services", {})
            self._bars(svcs.get(key) or {}, x, top + PAD + 37, 24)
            return 108
        agy, models = agy_models(self.app.data)
        for n, m in enumerate(models):
            base = top + PAD + 28 + n * 80
            if n: c.create_line(PAD + 4, base - 2, width - 4, base - 2, fill=LINE)
            name = str(m.get("name") or "")
            c.create_oval(x, base + 3, x + 6, base + 9, fill=agy_color(name), width=0)
            self.text(x + 10, base + 6, name, self.fs, DM)
            self._bars(m, x, base + 22, AGY_STEP, agy=True)
        if not models:
            self.text(x, top + PAD + 36, ("データなし " + str(agy.get("error") or "")[:30]).strip(), self.fs, MUTED)
            return 52
        return 28 + 80 * len(models)

    def _detail(self, key, x0, c1, c2, yy, LH, width):
        """詳細表示の1サービス分"""
        c, fd, fdb = self.c, self.fd, self.fdb
        svcs = (self.app.data or {}).get("services", {})
        service = svcs.get(key) or {}
        if key == "antigravity":
            agy, models = agy_models(self.app.data)
            cur = str(agy.get("current_model") or "")
            if cur:
                width = max(width, self.text(x0 + 8, yy + LH // 2, f"現在: {cur}", fd, DM) + PAD + 10); yy += LH
            for m in models:
                name = str(m.get("name") or "")
                c.create_oval(x0, yy + LH // 2 - 4, x0 + 8, yy + LH // 2 + 4, fill=agy_color(name), width=0)
                width = max(width, self.text(x0 + 14, yy + LH // 2, name, fdb) + PAD + 10); yy += LH
                tr = today_quota(m.get("five_hour"), m.get("weekly"))
                width = max(width, self.text(x0 + 8, yy + LH // 2, today_line(tr), fd, MUTED if tr.get("unknown") else tr["color"]) + PAD + 10); yy += LH
                yy, width = self._detail_rows(key, m, tr, x0, c1, c2, yy, LH, width)
            if not models:
                self.text(x0 + 8, yy + LH // 2, "データなし", fd, MUTED); yy += LH
            totals = agy.get("totals") or {}
            parts = []
            for wk, label in (("today", "今日"), ("weekly", "1週")):
                t = totals.get(wk)
                if t: parts.append(f"{label} {t.get('prompts', 0)}回/{t.get('steps', 0)}s ({fmt_tok(t.get('total_tokens'))})")
            if parts:
                width = max(width, self.text(x0 + 8, yy + LH // 2, " · ".join(parts), fd, DM) + PAD + 10); yy += LH
            a = todt(agy.get("as_of"))
        else:
            if self.key != "all":
                self.icon(key, x0, yy + LH // 2 - 7)
                width = max(width, self.text(x0 + 20, yy + LH // 2, self.name, fdb) + PAD + 10); yy += LH
            tr = today_quota(service.get("five_hour"), service.get("weekly"))
            tcol = MUTED if tr.get("unknown") else tr["color"]
            width = max(width, self.text(x0 + 8, yy + LH // 2, today_line(tr), fd, tcol) + PAD + 10); yy += LH
            yy, width = self._detail_rows(key, service, tr, x0, c1, c2, yy, LH, width)
            a = todt(service.get("as_of"))
            rc = service.get("reset_count")
            self.text(x0 + 8, yy + LH // 2, "リセット回数 " + ("不明" if rc is None else f"{rc}回"), fd, DM); yy += LH

        old = a and (dt.datetime.now(JST) - a).total_seconds() > 6 * 3600
        line = f"取得 {fmt(a)}（{ago(a)}）" if a else "取得 不明"
        if old: line += "  古い値"
        width = max(width, self.text(x0 + 8, yy + LH // 2, line, fd, "#eab308" if old else DM) + PAD + 10); yy += LH
        return yy, width

    def draw(self):
        c = self.c; c.delete("all"); self._halo = True
        combined = self.key == "all"
        width = 246
        keys = self.keys()

        # 小表示（まとめ表示の詳細では、同じ内容の小表示を省く）
        H = 0
        if not (combined and self.detail):
            for n, key in enumerate(keys):
                if n:
                    c.create_line(PAD + 2, H + 2, width - 4, H + 2, fill=LINE)
                    H += 4
                H += self._summary(key, H, width)

        # 右上のボタン
        # 詳細, まとめ/バラバラ, 更新, 閉じる
        y = PAD + 12
        btns = [
            ("b_det", "▲" if self.detail else "▼", self.toggle, "詳細（展開/折りたたみ）"),
            ("b_mode", "分" if combined else "合", self.app.switch_mode, "バラバラに表示" if combined else "まとめて表示"),
            ("b_rel", self.app.rel_label(), self.app.refresh, "今すぐ取得（Claude・Codex・Antigravity）"),
            ("b_close", "✕", self.close, "閉じる")
        ]

        # 詳細表示
        if self.detail:
            fd, fdb = self.fd, self.fdb
            if not combined:
                self._panel = c.create_rectangle(0, PAD + H + 1, 2000, 2000, fill=BG, outline=LINE)
            LH = fd.metrics("linespace") + 4
            x0 = PAD + 8
            c1 = x0 + 8 + fdb.measure("1w") + 12
            c2 = c1 + fdb.measure("残り100%") + 16
            if combined:
                yy = 0
                for n, key in enumerate(keys):
                    if n:
                        c.create_line(PAD + 2, yy + 2, width - PAD - 2, yy + 2, fill=LINE)
                        yy += 4
                    self._title(key, yy); yy += PAD + 24
                    yy, width = self._detail(key, x0, c1, c2, yy, LH, width)
            else:
                yy = PAD + H + 6
                c.create_line(PAD + 2, yy - 3, width - PAD - 2, yy - 3, fill=LINE)
                yy, width = self._detail(self.key, x0, c1, c2, yy, LH, width)

            fa = todt((self.app.data or {}).get("fetched_at"))
            fa_str = fa.strftime("%Y/%m/%d %H:%M:%S") if fa else "不明"
            msg = f"最終取得日時: {fa_str}" + (f"（{ago(fa)}）" if fa else "")
            if self.app.busy: msg += "  更新中…"
            if self.app.err: msg += "  更新失敗: " + self.app.err[:60]
            yy += 4; c.create_line(x0, yy - 2, width - PAD - 6, yy - 2, fill=LINE); yy += 2
            width = max(width, self.text(x0, yy + LH // 2, msg, fd, "#60a5fa" if fa else DM) + PAD + 10); yy += LH

            help_tag = "b_help"
            hx = x0
            c.create_text(hx, yy + LH // 2, text="説明（計算の見方）↗", anchor="w", font=fd, fill="#60a5fa", tags=help_tag)
            width = max(width, hx + fd.measure("説明（計算の見方）↗") + PAD + 10)
            c.tag_bind(help_tag, "<ButtonRelease-1>", lambda e: self.r.after(1, lambda: webbrowser.open(HELP_URL)))
            yy += LH
            height = yy + PAD + 2
            if not combined:
                c.coords(self._panel, 0, PAD + H + 1, width - 1, height - 1)
        else:
            height = PAD * 2 + H

        # ボタンは右端の幅が決まってから置く（小表示は幅246の位置）
        bx_start = 246 - 4 - len(btns) * 19
        for i, (tag, label, fn, tip) in enumerate(btns):
            btn_x = bx_start + i * 19
            c.create_rectangle(btn_x, PAD + 3, btn_x + 16, PAD + 21, outline=DM, fill=BG, tags=tag)
            c.create_text(btn_x + 8, y, text=label, font=self.fs, fill=FG, tags=tag)
            c.tag_bind(tag, "<ButtonRelease-1>", lambda e, fn=fn: self.r.after(1, fn))
            c.tag_bind(tag, "<Enter>", lambda e, t=tip: self.show_tip(e, t))
            c.tag_bind(tag, "<Leave>", lambda e: self.hide_tip())

        self._halo = False
        self.row_w, self.row_h = width, height

        c.config(width=width, height=height)
        self.sync_bg()
        self.r.after(10, self.clamp)

    def show_tip(self, e, text):
        self.hide_tip()
        if not text: return
        self.tip = tk.Toplevel(self.r); self.tip.overrideredirect(True); self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=text, bg="#000000", fg="#ffffff", font=self.fs, padx=4, pady=1, wraplength=240, justify="left").pack()
        self.tip.update_idletasks()
        y = e.y_root - self.tip.winfo_reqheight() - 14  # カーソルの上に出す
        wa = work_area(self.hwnd())
        if wa and y < wa[1]: y = e.y_root + 14  # 画面の上端では下に出す
        self.tip.geometry(f"+{e.x_root + 8}+{y}")

    def hide_tip(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None

    def hide_15m(self):
        self.hide_for_seconds(15 * 60, "15分間")

    def hide_until_reset(self):
        svcs = (self.app.data or {}).get("services", {})
        now = dt.datetime.now(JST)
        resets = []
        items = []
        for key in self.keys():
            items += agy_models(self.app.data)[1] if key == "antigravity" else [svcs.get(key) or {}]
        for item in items:
            for wk in ("five_hour", "weekly"):
                r = todt((item.get(wk) or {}).get("resets_at"))
                if r and r > now:
                    resets.append(r)
        if not resets:
            self.hide_for_seconds(3600, "1時間（リセット時刻不明のため）")
            return
        next_reset = min(resets)
        secs = int((next_reset - now).total_seconds())
        if secs <= 0:
            self.hide_for_seconds(15 * 60, "15分間")
            return
        self.hide_for_seconds(secs, f"次回リセット（{fmt(next_reset)}）まで")

    def hide_for_seconds(self, secs, label):
        if self.hidden_timer_id:
            try: self.r.after_cancel(self.hidden_timer_id)
            except Exception: pass
        self.hidden_timer_id = self.r.after(int(secs * 1000), self.unhide)
        self.r.withdraw()
        pass
        toast(f"{self.name} ウィジェット", f"{label}非表示にしました")

    def unhide(self):
        self.hidden_timer_id = None
        self.r.deiconify()
        pass
        self.sync_bg()
        self.draw()

    def close(self):
        self.save_pos()
        self.r.destroy()
        pass
        self.app.on_widget_close(self.key)

    def clamp(self):
        if not self.r.winfo_exists(): return
        wa = work_area(self.hwnd())
        if not wa: return
        L, T, R, B, _ = wa
        self.r.update_idletasks()
        w, h, x, y = self.r.winfo_width(), self.r.winfo_height(), self.r.winfo_x(), self.r.winfo_y()
        if self.first:
            self.first = False
            try:
                r = wintypes.RECT(); ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
                k = self.r.winfo_screenwidth() / (ctypes.windll.user32.GetSystemMetrics(0) or 1)
                L, T, R, B = (round(v * k) for v in (r.left, r.top, r.right, r.bottom))
            except Exception: pass
            offset = 0 if self.key == "all" else [k for k, _ in SERVICES].index(self.key) * (w + MARGIN + 4)
            x, y = R - w - MARGIN - offset, T + MARGIN
            self.r.geometry(f"+{x}+{y}"); self.r.attributes("-alpha", 1.0); self.save_pos(xy=(x, y)); return
        nx = max(L + MARGIN, min(x, R - w - MARGIN)); ny = max(T + MARGIN, min(y, B - h - MARGIN))
        home = getattr(self, "home", None)
        if home:
            hx, hy, hw, hh, ar, ab = home
            if self.detail:
                nx = hx + hw - w if ar else hx; ny = hy + hh - h if ab else hy
                nx = max(L + MARGIN, min(nx, R - w - MARGIN)); ny = max(T + MARGIN, min(ny, B - h - MARGIN))
            else:
                nx, ny = hx, hy; self.home = None
            if (nx, ny) != (x, y): self.r.geometry(f"+{nx}+{ny}")
            return
        if (nx, ny) != (x, y): self.r.geometry(f"+{nx}+{ny}"); self.save_pos(xy=(nx, ny))


class AIUsageApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()  # ルートは非表示

        self.data = None
        self.busy = False
        self.status = None
        self.err = None
        self.spin = 0

        self.mode = self.load_pos("mode") or "combined"  # 初期値はまとめて表示
        self.widgets = {}
        self.build_widgets()

        self.reload()
        self.loop()
        self.root.after(5000, self.check_resets)
        try:
            sys.path.insert(0, os.path.join(os.path.dirname(HERE), "collector"))
            import api_server
            httpd = api_server.start_api_server_thread(on_updated=lambda: self.root.after(0, self.reload))
            if httpd is None:
                print("api_server: port 8768 already in use or failed to bind")
        except Exception as e:
            print(f"api_server start error: {e}")
        if "--test-toast" in sys.argv:
            toast("AI利用枠ウィジェット", "テスト通知: 表示確認用")

    def build_widgets(self):
        for key, name in ([("all", "AI利用枠")] if self.mode == "combined" else SERVICES):
            self.widgets[key] = ServiceWidget(self, key, name)

    def switch_mode(self):
        for w in self.widgets.values():
            w.save_pos()
            w.hide_tip()
            w.r.destroy()
        self.widgets.clear()
        self.mode = "separate" if self.mode == "combined" else "combined"
        try:
            os.makedirs(STATE, exist_ok=True)
            try: saved = json.load(open(POS, encoding="utf-8"))
            except Exception: saved = {}
            saved["mode"] = self.mode
            json.dump(saved, open(POS, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception:
            pass
        self.build_widgets()

    def load_pos(self, key):
        try:
            p = json.load(open(POS, encoding="utf-8"))
            if isinstance(p, dict):
                if key in p:
                    return p[key]
                if key == "mode":
                    return None
                if key == "all":  # 初回は、一番上にあった個別ウィンドウの位置に出す
                    saved = [p[k] for k, _ in SERVICES if k in p]
                    return min(saved, key=lambda v: v["y"]) if saved else None
                if "x" in p and "y" in p:  # 旧単一設定からのマイグレーション
                    base_x = int(p["x"])
                    base_y = int(p["y"])
                    if key == "claude":
                        return {"x": base_x, "y": base_y}
                    else:
                        return {"x": base_x + 254 * [k for k, _ in SERVICES].index(key), "y": base_y}
        except Exception:
            pass
        return None

    def save_pos(self, key, x, y, w, h):
        try:
            os.makedirs(STATE, exist_ok=True)
            try:
                all_pos = json.load(open(POS, encoding="utf-8"))
                if not isinstance(all_pos, dict): all_pos = {}
            except Exception:
                all_pos = {}
            all_pos[key] = {"x": x, "y": y, "w": w, "h": h}
            json.dump(all_pos, open(POS, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception:
            pass

    def rel_label(self):
        if self.busy: return "◐◓◑◒"[self.spin % 4]
        return {"ok": "✓", "ng": "✗"}.get(self.status, "↻")

    def loop(self):
        self.reload()
        self.root.after(5 * 60 * 1000, self.loop)

    def reload(self):
        try:
            self.data = json.load(open(DATA, encoding="utf-8"))
            try: export_browser_data(self.data)
            except (OSError, ValueError, TypeError): pass
        except Exception:
            self.data = None
        for w in self.widgets.values():
            w.draw()

    def check_resets(self):
        try:
            try: done = json.load(open(NOTIFIED, encoding="utf-8"))
            except Exception: done = {}
            now = dt.datetime.now(JST); fired = []; changed = False
            svcs = (self.data or {}).get("services", {})
            for key, name in SERVICES:
                for wk, wl in WINS:
                    d = todt(((svcs.get(key) or {}).get(wk) or {}).get("resets_at"))
                    if not d or d > now: continue
                    k = f"{key}:{wk}:{d.isoformat()}"
                    if k in done: continue
                    done[k] = now.isoformat(timespec="seconds"); changed = True
                    if (now - d).total_seconds() <= NOTIFY_MAX_AGE:
                        toast(f"{name} の{'5時間' if wk == 'five_hour' else '週間'}枠がリセットされました",
                              f"リセット時刻 {fmt(d)}")
                        fired.append(key)
            for m in agy_models(self.data)[1]:
                for wk in ("five_hour", "weekly"):
                    d = todt((m.get(wk) or {}).get("resets_at"))
                    if not d or d > now: continue
                    k = f"antigravity:{m.get('key')}:{wk}:{d.isoformat()}"
                    if k in done: continue
                    done[k] = now.isoformat(timespec="seconds"); changed = True
                    if (now - d).total_seconds() <= NOTIFY_MAX_AGE:
                        toast(f"Antigravity {m.get('name')} の{'5時間' if wk == 'five_hour' else '週間'}枠がリセットされました",
                              f"リセット時刻 {fmt(d)}")
                        fired.append("antigravity")
            if changed:
                cut = (now - dt.timedelta(days=30)).isoformat()
                done = {k: v for k, v in done.items() if v >= cut}
                os.makedirs(STATE, exist_ok=True); json.dump(done, open(NOTIFIED, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            if fired and not self.busy:
                if "claude" in fired: self.root.after(60 * 1000, self.refresh)
                else: self.root.after(60 * 1000, self.fetch_codex)
        except Exception:
            pass
        self.root.after(60 * 1000, self.check_resets)

    def fetch_codex(self):
        if self.busy: return
        def run():
            try:
                py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                subprocess.run([py if os.path.exists(py) else sys.executable, os.path.join(os.path.dirname(HERE), "collector", "collector.py"),
                                "--reason", "widget-reset", "--no-push"], timeout=180, creationflags=0x08000000, stdin=subprocess.DEVNULL, capture_output=True)
            except Exception: pass
            self.root.after(0, self.reload)
        threading.Thread(target=run, daemon=True).start()

    def refresh(self):
        if self.busy: return
        self.busy = True; self.status = None; self.err = None
        for w in self.widgets.values():
            w.draw()
        self.animate()
        threading.Thread(target=self._work, daemon=True).start()

    def animate(self):
        if not self.busy: return
        self.spin += 1
        for w in self.widgets.values():
            w.draw()
        self.root.after(250, self.animate)

    def _work(self):
        err = None
        try:
            before = (json.load(open(DATA, encoding="utf-8")) or {}).get("fetched_at")
        except Exception:
            before = None
        try:
            ps = os.path.join(os.path.dirname(HERE), "collector", "claude_ping.ps1")
            r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ps],
                               capture_output=True, timeout=240, creationflags=0x08000000, stdin=subprocess.DEVNULL)
            after = (json.load(open(DATA, encoding="utf-8")) or {}).get("fetched_at")
            if after == before:
                err = "データが更新されませんでした（別の取得が実行中の可能性）"
            else:
                logp = os.path.join(STATE, "collector.log")
                try:
                    tail = open(logp, encoding="utf-8", errors="replace").read()[-3000:]
                    last = [l for l in tail.splitlines() if "ping:" in l or "push error" in l]
                    if last and "updated=False" in last[-1]: err = "Claude の値を取れませんでした（Codex は更新）"
                    elif any("push error" in l for l in last[-2:]): err = "公開ページへの反映に失敗"
                except Exception: pass
        except subprocess.TimeoutExpired:
            err = "タイムアウト"
        except Exception as e:
            err = str(e)
        self.root.after(0, self._done, err)

    def _done(self, err):
        self.busy = False; self.err = err; self.status = "ng" if err else "ok"
        self.reload()
        self.root.after(3000 if not err else 8000, self._clear_status)

    def _clear_status(self):
        if not self.busy:
            self.status = None
            for w in self.widgets.values():
                w.draw()

    def on_widget_close(self, key):
        if key in self.widgets:
            del self.widgets[key]
        if not self.widgets:
            self.root.quit()


QUIT_EVENT = "Local\\AIUsageDashboardWidgetQuit"


def quit_event():
    k = ctypes.windll.kernel32
    k.CreateEventW.restype = wintypes.HANDLE
    return k.CreateEventW(None, False, False, QUIT_EVENT)


def release_window_hotkey():
    """ショートカットキーで起動すると、Windows は最初のウィンドウに Ctrl+Alt+R を割り当てる。
    残すと次の Ctrl+Alt+R がそのウィンドウの前面化になり --toggle が起動しないので、外す。"""
    u = ctypes.windll.user32
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def clear(hwnd, _):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            u.SendMessageW(hwnd, 0x0032, 0, 0)  # WM_SETHOTKEY: 割り当てなし
        return True

    u.EnumWindows(proc(clear), 0)


def watch_quit(app):
    """起動中だけ Ctrl+Shift+R を終了キーにする。Ctrl+Alt+R（ショートカットの --toggle）の終了合図もここで受ける。"""
    ev = quit_event()
    k = ctypes.windll.kernel32
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetEvent.argtypes = [wintypes.HANDLE]

    force = threading.Event()  # Ctrl+Shift+R は非表示中でも終了

    def hotkey():
        u = ctypes.windll.user32
        if not u.RegisterHotKey(None, 1, 0x0002 | 0x0004 | 0x4000, 0x52):  # Ctrl+Shift+R
            return
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                force.set()

    threading.Thread(target=hotkey, daemon=True).start()

    def poll():
        if force.is_set():
            app.root.quit()
            return
        if k.WaitForSingleObject(ev, 0) == 0:
            shown = [w for w in app.widgets.values() if w.r.state() != "withdrawn"]
            if shown:
                app.root.quit()
                return
            for w in app.widgets.values():  # 一時非表示中の Ctrl+Alt+R は再表示
                if w.hidden_timer_id:
                    w.r.after_cancel(w.hidden_timer_id)
                w.unhide()
        app.root.after(200, poll)

    poll()
    for ms in (100, 2000):  # ウィンドウが出そろう前後の2回
        app.root.after(ms, release_window_hotkey)


def single_instance():
    try:
        k = ctypes.windll.kernel32
        k.CreateMutexW.restype = wintypes.HANDLE
        h = k.CreateMutexW(None, False, "Local\\AIUsageDashboardWidget")
        return h if k.GetLastError() != 183 else None
    except Exception:
        return True

if __name__ == "__main__":
    import traceback
    log_file = r"C:\Users\kimih\ai-usage-dashboard\desktop\debug.log"
    with open(log_file, "a", encoding="utf-8") as lf:
        lf.write(f"--- Started at {dt.datetime.now()} ---\n")
    try:
        _mutex = single_instance()
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"Mutex: {_mutex}\n")
        if _mutex:
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write("Initializing AIUsageApp...\n")
            app = AIUsageApp()
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write("Starting mainloop...\n")
            watch_quit(app)
            app.root.mainloop()
        elif "--toggle" in sys.argv:  # 起動中にもう一度ショートカットを押した → 終了
            ev = quit_event()
            ctypes.windll.kernel32.SetEvent.argtypes = [wintypes.HANDLE]
            ctypes.windll.kernel32.SetEvent(ev)
    except Exception as e:
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write("EXCEPTION: " + traceback.format_exc() + "\n")
