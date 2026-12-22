"""Tkinter client for the Catan game.

Only a thin view: every rule is enforced by the authoritative server.  The
client sends intents (build / roll / trade / ...) and renders the state it
receives.  It never trusts its own local copy for validation.
"""

import math
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from core.constants import (
    RESOURCES,
    RESOURCE_FA,
    DEV_CARD_FA,
    TILE_FA,
)
from core.ds.circular_queue import CircularQueue
from .board_view import BoardView
from .network import GameClient

FONT = ("Tahoma", 9)
FONT_B = ("Tahoma", 10, "bold")
FONT_T = ("Tahoma", 13, "bold")
FONT_S = ("Tahoma", 8)

BG_DARK = "#0b2545"
BG_PANEL = "#13315c"
BG_CARD = "#1b3a66"
FG_MAIN = "#f8f9fa"
FG_MUTED = "#a9c0e0"
ACCENT = "#ffd166"
GOOD = "#80ed99"
BAD = "#ff8fa3"

PHASE_FA = {
    "LOBBY": "انتظار برای بازیکنان",
    "SETUP_FORWARD": "استقرار اولیه — دور نخست",
    "SETUP_REVERSE": "استقرار اولیه — دور دوم",
    "WAIT_ROLL": "انتظار پرتاب تاس",
    "DISCARD": "دورریزی منابع",
    "ROBBER": "جابه‌جایی راهزن",
    "ACTION": "فاز عملیات",
    "TRADE_PENDING": "انتظار پاسخ معامله",
    "CARD_PENDING": "اجرای اثر کارت توسعه",
    "PAUSED": "بازی متوقف شده (قطع اتصال)",
    "FINISHED": "پایان مسابقه",
}

WIN_POINTS = 10
SETTLEMENT_COST = [1, 1, 1, 1, 0]
CITY_COST = [0, 0, 3, 0, 2]
CARD_COST = [0, 0, 1, 1, 1]


def _vector_text(vector) -> str:
    parts = []
    for resource, amount in enumerate(vector or []):
        if amount:
            parts.append(f"{amount} {RESOURCE_FA[RESOURCES[resource]]}")
    return "، ".join(parts) if parts else "هیچ"


# ====================================================================== #
# Dialogs
# ====================================================================== #
class ResourcePicker(tk.Toplevel):
    """A small window with one spinbox per resource."""

    def __init__(self, master, title, prompt, total, maximums, on_confirm):
        super().__init__(master)
        self.title(title)
        self.configure(bg=BG_PANEL)
        self.resizable(False, False)
        self.transient(master)
        self.total = total
        self.maximums = list(maximums)
        self.on_confirm = on_confirm
        self.vars = []

        tk.Label(self, text=prompt, bg=BG_PANEL, fg=FG_MAIN, font=FONT_B,
                 wraplength=300, justify="right").grid(
            row=0, column=0, columnspan=3, padx=14, pady=(12, 8))

        for index, resource in enumerate(RESOURCES):
            tk.Label(self, text=RESOURCE_FA[resource], bg=BG_PANEL, fg=FG_MAIN,
                     font=FONT).grid(row=index + 1, column=0, sticky="e",
                                     padx=(14, 6), pady=3)
            tk.Label(self, text=f"حداکثر {self.maximums[index]}", bg=BG_PANEL,
                     fg=FG_MUTED, font=FONT_S).grid(row=index + 1, column=1,
                                                    sticky="w", padx=4, pady=3)
            var = tk.IntVar(value=0)
            spin = tk.Spinbox(self, from_=0, to=max(0, self.maximums[index]),
                              textvariable=var, width=6, font=FONT,
                              justify="center")
            spin.grid(row=index + 1, column=2, padx=(6, 14), pady=3)
            var.trace_add("write", lambda *_: self._update())
            self.vars.append(var)

        self.sum_label = tk.Label(self, text="", bg=BG_PANEL, fg=FG_MAIN, font=FONT_B)
        self.sum_label.grid(row=6, column=0, columnspan=3, pady=(8, 4))

        buttons = tk.Frame(self, bg=BG_PANEL)
        buttons.grid(row=7, column=0, columnspan=3, padx=14, pady=(0, 12), sticky="ew")
        tk.Button(buttons, text="تأیید", command=self._ok, bg="#2a9d8f", fg="white",
                  font=FONT_B, relief="flat", padx=14, pady=4).pack(side="right", padx=4)
        tk.Button(buttons, text="پرکردن خودکار", command=self._auto, bg=BG_CARD,
                  fg=FG_MAIN, font=FONT, relief="flat", padx=10, pady=4).pack(side="right", padx=4)
        tk.Button(buttons, text="لغو", command=self.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=10, pady=4).pack(side="left", padx=4)

        self._auto()
        self._update()
        self.update_idletasks()
        self._center_on_parent(master)

    def _center_on_parent(self, master):
        try:
            x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
            y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 2
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    def _values(self):
        out = []
        for var in self.vars:
            try:
                value = int(var.get())
            except (tk.TclError, ValueError):
                value = 0
            out.append(max(0, value))
        return out

    def _update(self):
        values = self._values()
        current = sum(values)
        color = GOOD if current == self.total else ACCENT
        self.sum_label.configure(text=f"مجموع انتخاب‌شده: {current} از {self.total}",
                                 fg=color)

    def _auto(self):
        left = self.total
        for index, var in enumerate(self.vars):
            take = min(left, self.maximums[index])
            var.set(max(0, take))
            left -= take

    def _ok(self):
        values = self._values()
        for index, value in enumerate(values):
            if value > self.maximums[index]:
                self.sum_label.configure(text="مقدار بیش از موجودی است", fg=BAD)
                return
        if sum(values) != self.total:
            self.sum_label.configure(text=f"باید دقیقاً {self.total} کارت انتخاب شود", fg=BAD)
            return
        callback = self.on_confirm
        self.destroy()
        callback(values)


# ====================================================================== #
# Main application
# ====================================================================== #
class CatanApp(tk.Tk):
    def __init__(self, host: str = "127.0.0.1", port: int = 5050, name: str = "Player"):
        super().__init__()
        self.host = host
        self.port = port
        self.player_name = (name or "").strip() or "Player"

        self.client = None
        self.state = None
        self.me = None
        self.token = None
        self.profile = None
        self.selected_vertex = None
        self.route = None
        self.route_version = None
        self.pending_requests = {}
        self._dialog_key = None
        self._dialog_open = None
        self._indexed_board = None
        self.v_edges = {}
        self.e_by_id = {}
        self._res_labels = []
        self._player_rows = []
        self._card_list = []
        self._connected = False

        # Thread-safe inbox: the network reader thread pushes callables here
        # (inside our hand written CircularQueue) and a Tk timer drains it on
        # the GUI thread.  Tkinter widgets are never touched by other threads.
        self._inbox = CircularQueue(32)
        self._inbox_lock = threading.Lock()
        self._inbox_timer = None

        self.title("بازی کاتان — کلاینت")
        self.geometry("1240x860")
        self.minsize(1020, 720)
        self.configure(bg=BG_DARK)
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)

        self.mode_var = tk.StringVar(value="auto")
        self.status_var = tk.StringVar(value="در حال اتصال به سرور…")
        self.header_var = tk.StringVar(value="")
        self.sub_header_var = tk.StringVar(value="")
        self.profile_var = tk.StringVar(value="")

        self._build_ui()
        self._inbox_timer = self.after(20, self._drain_inbox)
        self.after(250, self._connect)

    # ================================================================== #
    # construction of the static widgets
    # ================================================================== #
    def _build_ui(self):
        # ---- log strip (bottom) ------------------------------------ #
        log_frame = tk.Frame(self, bg=BG_DARK)
        log_frame.pack(side="bottom", fill="x")
        tk.Label(log_frame, text="رویدادها", bg=BG_DARK, fg=FG_MUTED,
                 font=FONT_S, anchor="e").pack(fill="x", padx=8)
        log_inner = tk.Frame(log_frame, bg=BG_DARK)
        log_inner.pack(fill="x", padx=8, pady=(0, 6))
        scroll = tk.Scrollbar(log_inner)
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(log_inner, height=6, bg="#081a30", fg=FG_MAIN,
                                font=FONT, relief="flat", wrap="word",
                                state="disabled", yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="x", expand=True)
        scroll.configure(command=self.log_text.yview)

        # ---- main area --------------------------------------------- #
        main = tk.Frame(self, bg=BG_DARK)
        main.pack(side="top", fill="both", expand=True)

        self.board_view = BoardView(main, width=780, height=690)
        self.board_view.pack(side="left", fill="both", expand=True)
        self.board_view.bind("<Button-1>", self._on_board_click)
        self.board_view.bind("<Configure>", lambda _event: self.board_view.redraw())

        panel = tk.Frame(main, bg=BG_PANEL, width=430)
        panel.pack(side="right", fill="y")
        panel.pack_propagate(False)

        # header
        header = tk.Frame(panel, bg=BG_PANEL)
        header.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(header, textvariable=self.header_var, bg=BG_PANEL, fg=FG_MAIN,
                 font=FONT_T, anchor="e").pack(fill="x")
        tk.Label(header, textvariable=self.sub_header_var, bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT, anchor="e").pack(fill="x")
        self.profile_label = tk.Label(header, textvariable=self.profile_var, bg=BG_PANEL,
                                      fg=FG_MUTED, font=FONT_S, anchor="e")
        self.profile_label.pack(fill="x")
        self.retry_button = tk.Button(header, text="اتصال دوباره", command=self._retry_connect,
                                      bg="#e76f51", fg="white", font=FONT_B, relief="flat")

        self.status_label = tk.Label(panel, textvariable=self.status_var, bg=BG_PANEL,
                                     fg=ACCENT, font=FONT, anchor="e", wraplength=405,
                                     justify="right")
        self.status_label.pack(fill="x", padx=10, pady=(2, 4))

        # my resources
        res_frame = tk.Frame(panel, bg=BG_PANEL)
        res_frame.pack(fill="x", padx=10, pady=2)
        for resource in RESOURCES:
            cell = tk.Frame(res_frame, bg=BG_CARD, bd=0, highlightthickness=1,
                            highlightbackground="#2c4d7c")
            cell.pack(side="left", fill="x", expand=True, padx=1)
            tk.Label(cell, text=RESOURCE_FA[resource], bg=BG_CARD, fg=FG_MUTED,
                     font=FONT_S).pack()
            value = tk.Label(cell, text="0", bg=BG_CARD, fg=FG_MAIN, font=FONT_B)
            value.pack()
            self._res_labels.append(value)

        # ---- pending / action context frame ------------------------ #
        self.pending_frame = tk.Frame(panel, bg=BG_PANEL)
        self.pending_frame.pack(fill="x", padx=10, pady=(4, 2))

        # ---- mode + action buttons --------------------------------- #
        mode_frame = tk.Frame(panel, bg=BG_PANEL)
        mode_frame.pack(fill="x", padx=10, pady=(2, 2))
        tk.Label(mode_frame, text="حالت کلیک:", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT_S).pack(side="right", padx=(0, 4))
        for value, label in (("auto", "خودکار"), ("road", "جاده"),
                             ("settlement", "شهرک"), ("city", "شهر"),
                             ("route", "مسیر")):
            tk.Radiobutton(mode_frame, text=label, value=value, variable=self.mode_var,
                           indicatoron=0, command=self._on_mode_change,
                           bg=BG_CARD, fg=FG_MAIN, selectcolor="#1d4ed8",
                           activebackground=BG_CARD, activeforeground=FG_MAIN,
                           font=FONT_S, relief="flat", padx=5, pady=2).pack(side="left", padx=1)

        actions = tk.Frame(panel, bg=BG_PANEL)
        actions.pack(fill="x", padx=10, pady=2)
        self.buttons = {}
        button_specs = [
            ("roll", "🎲 پرتاب تاس", self._act_roll),
            ("end", "پایان نوبت", self._act_end_turn),
            ("buy", "خرید کارت توسعه", self._act_buy_card),
            ("bank", "مبادلهٔ ۴ به ۱ با بانک", self._act_bank_trade_dialog),
            ("trade", "پیشنهاد معامله به بازیکن", self._act_propose_trade_dialog),
            ("longest", "طولانی‌ترین جادهٔ من", self._act_longest_road),
            ("leaderboard", "جدول رتبه‌بندی", self._act_leaderboard),
            ("report", "گزارش مسابقات", self._act_report_dialog),
        ]
        for index, (key, text, command) in enumerate(button_specs):
            button = tk.Button(actions, text=text, command=command, bg=BG_CARD,
                               fg=FG_MAIN, font=FONT, relief="flat", padx=6, pady=4,
                               state="disabled", activebackground="#244b7a",
                               activeforeground=FG_MAIN)
            button.grid(row=index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
            actions.columnconfigure(index % 2, weight=1)
            self.buttons[key] = button

        # ---- players ----------------------------------------------- #
        players_frame = tk.LabelFrame(panel, text=" بازیکنان ", bg=BG_PANEL,
                                      fg=FG_MUTED, font=FONT_S)
        players_frame.pack(fill="x", padx=10, pady=(6, 2))
        for _ in range(4):
            label = tk.Label(players_frame, text="", bg=BG_PANEL, fg=FG_MAIN,
                             font=FONT_S, anchor="e", justify="right")
            label.pack(fill="x", padx=4, pady=1)
            self._player_rows.append(label)

        # ---- development cards ------------------------------------- #
        cards_frame = tk.LabelFrame(panel, text=" کارت‌های توسعهٔ من ", bg=BG_PANEL,
                                    fg=FG_MUTED, font=FONT_S)
        cards_frame.pack(fill="both", expand=True, padx=10, pady=(4, 6))
        self.cards_list = tk.Listbox(cards_frame, height=4, bg="#081a30", fg=FG_MAIN,
                                     font=FONT, relief="flat", selectbackground="#1d4ed8",
                                     exportselection=False)
        self.cards_list.pack(side="left", fill="both", expand=True, padx=(4, 2), pady=4)
        self.play_card_button = tk.Button(cards_frame, text="بازی\nکارت", command=self._act_play_card,
                                          bg="#2a9d8f", fg="white", font=FONT,
                                          relief="flat", state="disabled", padx=6)
        self.play_card_button.pack(side="right", fill="y", padx=(2, 4), pady=4)

        # ---- hint -------------------------------------------------- #
        tk.Label(panel,
                 text="راهنما: کلیک روی یال = جاده | کلیک روی تقاطع = شهرک/ارتقا | "
                      "در فاز راهزن روی زمین کلیک کنید.",
                 bg=BG_PANEL, fg=FG_MUTED, font=FONT_S, wraplength=405,
                 justify="right", anchor="e").pack(fill="x", padx=10, pady=(0, 6))

    # ================================================================== #
    # networking
    # ================================================================== #
    def _post(self, function, *args):
        with self._inbox_lock:
            self._inbox.enqueue((function, args))

    def _drain_inbox(self):
        try:
            while True:
                with self._inbox_lock:
                    if self._inbox.is_empty():
                        break
                    function, args = self._inbox.dequeue()
                function(*args)
        except tk.TclError:
            return
        try:
            self._inbox_timer = self.after(20, self._drain_inbox)
        except tk.TclError:
            pass

    def _new_client(self):
        return GameClient(
            post=self._post,
            on_welcome=self._on_welcome,
            on_state=self._on_state,
            on_event=self._on_event,
            on_ack=self._on_ack,
            on_error=self._on_error,
            on_finished=self._on_finished,
            on_close=self._on_client_close,
        )

    def _connect(self):
        if self.client is not None:
            self.client.close()
        client = self._new_client()
        try:
            client.connect(self.host, self.port)
        except OSError as error:
            self.client = None
            self._connected = False
            self.status_var.set(f"اتصال به سرور {self.host}:{self.port} برقرار نشد: {error}")
            self.status_label.configure(fg=BAD)
            self.retry_button.pack(fill="x", pady=(4, 0))
            self._log(f"اتصال ناموفق: {error}")
            return
        self.client = client
        self._connected = True
        self.retry_button.pack_forget()
        self.status_label.configure(fg=ACCENT)
        self.status_var.set("اتصال برقرار شد؛ در حال ورود به بازی…")
        self._send("JOIN", {"name": self.player_name})

    def _retry_connect(self):
        if self.me is not None and self.token is not None:
            self._reconnect()
        else:
            self._connect()

    def _reconnect(self):
        if self.client is not None:
            self.client.close()
        client = self._new_client()
        try:
            client.connect(self.host, self.port)
        except OSError as error:
            self.status_var.set(f"اتصال دوباره ناموفق بود: {error}")
            self.status_label.configure(fg=BAD)
            return
        self.client = client
        self._connected = True
        self.retry_button.pack_forget()
        self._send("RECONNECT", {"playerId": self.me, "token": self.token})

    def _send(self, message_type, payload=None, kind=None):
        if self.client is None or not self.client.is_connected():
            self._set_status("اتصال به سرور برقرار نیست", error=True)
            return None
        request_id = self.client.send(message_type, payload)
        if kind is not None:
            self.pending_requests[request_id] = kind
        return request_id

    # ================================================================== #
    # network callbacks (always executed on the GUI thread)
    # ================================================================== #
    def _on_welcome(self, message):
        self.me = message.get("playerId")
        self.token = message.get("token")
        profile = message.get("profile")
        if profile:
            self.profile = profile
            self.profile_var.set(
                f"پروفایل: {profile.get('name', '')} | مسابقات: {profile.get('matches', 0)}"
                f" | بردها: {profile.get('wins', 0)} | مجموع امتیاز: {profile.get('totalPoints', 0)}")
            self.title(f"بازی کاتان — {profile.get('name', self.player_name)}")
        if message.get("reconnected"):
            self._log("اتصال دوباره برقرار شد.")
            self._set_status("اتصال دوباره برقرار شد")
        else:
            self._log(f"به بازی خوش آمدید، {self.player_name} (شناسهٔ بازیکن {self.me}).")

    def _on_state(self, state):
        if not isinstance(state, dict) or "phase" not in state:
            return
        self.state = state
        if self.route is not None and self.route_version != state.get("version"):
            self.route = None
            self.route_version = None
        self._ensure_board_index()
        self._refresh()

    def _on_event(self, event):
        message = event.get("message")
        if message:
            self._log(message)

    def _on_ack(self, request_id, data, version):
        kind = self.pending_requests.pop(request_id, None)
        if kind == "ROUTE":
            self._show_route(data)
        elif kind == "LONGEST_ROAD":
            self._show_longest_road(data)
        elif kind == "LEADERBOARD":
            self._show_leaderboard(data)
        elif kind == "REPORT":
            self._show_report(data)

    def _on_error(self, request_id, code, message):
        self.pending_requests.pop(request_id, None)
        self._log(f"خطا [{code}]: {message}")
        self._set_status(f"خطا: {message}", error=True)
        self.bell()

    def _on_finished(self, message):
        result = message.get("result") or {}
        if message.get("aborted") or not result:
            self._log("مسابقه بدون ثبت نتیجه خاتمه یافت (قطع طولانی اتصال).")
            self._set_status("مسابقه بدون نتیجه خاتمه یافت")
            messagebox.showinfo("پایان مسابقه",
                                "مسابقه به دلیل قطع طولانی اتصال بدون ثبت نتیجه خاتمه یافت.",
                                parent=self)
            return
        names = {}
        for key, value in (state.get("names") or {}).items():
            names[int(key)] = value
        if not names and self.state:
            for player in self.state.get("players", []):
                names[player["id"]] = player["name"]
        winner = result.get("winner")
        winner_name = names.get(winner, f"بازیکن {winner}") if winner is not None else "—"
        points = result.get("finalPoints") or {}
        lines = [f"{names.get(int(pid), f'بازیکن {pid}')}: {pts} امتیاز"
                 for pid, pts in points.items()]
        text = f"برنده: {winner_name}\n" + "\n".join(lines)
        self._log("🏆 " + text.replace("\n", " | "))
        self._set_status("مسابقه پایان یافت")
        messagebox.showinfo("پایان مسابقه", text, parent=self)

    def _on_client_close(self):
        self._connected = False
        self.status_var.set("اتصال به سرور قطع شد.")
        self.status_label.configure(fg=BAD)
        self.retry_button.pack(fill="x", pady=(4, 0))
        self._log("اتصال به سرور قطع شد.")
        if self.state and self.state.get("phase") in ("PAUSED",):
            self._refresh()

    # ================================================================== #
    # helpers
    # ================================================================== #
    def _set_status(self, text, error=False):
        self.status_var.set(text)
        self.status_label.configure(fg=BAD if error else ACCENT)

    def _log(self, text):
        line = f"[{time.strftime('%H:%M:%S')}] {text}\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _ensure_board_index(self):
        board = (self.state or {}).get("board")
        if not board or board is self._indexed_board:
            return
        self._indexed_board = board
        self.v_edges = {vertex["id"]: [] for vertex in board["vertices"]}
        self.e_by_id = {}
        for edge in board["edges"]:
            self.e_by_id[edge["id"]] = edge
            self.v_edges[edge["a"]].append(edge["id"])
            self.v_edges[edge["b"]].append(edge["id"])

    def _player_name(self, pid):
        if pid is None:
            return "—"
        for player in (self.state or {}).get("players", []):
            if player["id"] == pid:
                return player["name"]
        return f"بازیکن {pid}"

    def _my_turn(self):
        st = self.state
        return bool(st and self.me is not None and st.get("currentPlayer") == self.me
                    and st.get("phase") not in ("LOBBY", "FINISHED"))

    def _edge_connected(self, pid, edge):
        board = self.state["board"]
        vertices = board["vertices"]
        for vid in (edge["a"], edge["b"]):
            building = vertices[vid]["building"]
            if building and building["owner"] != pid:
                continue
            if building and building["owner"] == pid:
                return True
            for eid in self.v_edges[vid]:
                if eid != edge["id"] and self.e_by_id[eid]["owner"] == pid:
                    return True
        return False

    def _legal_settlement_vertices(self, pid, need_road):
        board = self.state["board"]
        vertices = board["vertices"]
        out = []
        for vertex in vertices:
            if vertex["building"] is not None:
                continue
            if any(vertices[n]["building"] is not None for n in vertex["neighbors"]):
                continue
            if need_road and not any(self.e_by_id[eid]["owner"] == pid
                                     for eid in self.v_edges[vertex["id"]]):
                continue
            out.append(vertex["id"])
        return out

    def _free_adjacent_edges(self, vertex_id):
        board = self.state["board"]
        out = []
        for eid in self.v_edges.get(vertex_id, []):
            if self.e_by_id[eid]["owner"] is None:
                out.append(eid)
        return out

    # ================================================================== #
    # refresh
    # ================================================================== #
    def _refresh(self):
        st = self.state
        if not st:
            return
        phase = st.get("phase", "LOBBY")
        current = st.get("currentPlayer")

        # ---- header ------------------------------------------------ #
        self.header_var.set(f"فاز: {PHASE_FA.get(phase, phase)}")
        parts = [f"نوبت {st.get('turnNo', 0)}"]
        if current is not None:
            parts.append(f"بازیکن نوبت: {self._player_name(current)}")
        dice = st.get("dice")
        if dice:
            parts.append(f"تاس: {dice.get('d1')}+{dice.get('d2')}={dice.get('total')}")
        if st.get("winner") is not None:
            parts.append(f"برنده: {self._player_name(st['winner'])}")
        self.sub_header_var.set("  |  ".join(parts))

        you = st.get("you") or {}
        resources = you.get("resources")
        for index, label in enumerate(self._res_labels):
            count = resources[index] if resources else 0
            label.configure(text=str(count),
                            fg=GOOD if resources and count > 0 else FG_MAIN)

        # ---- buttons ---------------------------------------------- #
        my_turn = self.me is not None and current == self.me and phase not in ("LOBBY", "FINISHED")
        active = self._connected and phase not in ("LOBBY", "FINISHED", "PAUSED")

        def enable(key, condition):
            self.buttons[key].configure(state="normal" if condition else "disabled")

        enable("roll", active and my_turn and phase == "WAIT_ROLL")
        enable("end", active and my_turn and phase == "ACTION"
               and st.get("pendingTrade") is None and st.get("pendingCard") is None)
        enable("buy", active and my_turn and phase == "ACTION" and st.get("deckCount", 0) > 0)
        enable("bank", active and my_turn and phase == "ACTION")
        enable("trade", active and my_turn and phase == "ACTION"
               and st.get("pendingTrade") is None)
        enable("longest", active)
        enable("leaderboard", self._connected)
        enable("report", self._connected)

        kind = you.get("kind")

        # ---- pending context -------------------------------------- #
        for child in self.pending_frame.winfo_children():
            child.destroy()
        self._build_pending_frame(st, phase, current, my_turn)

        # ---- players ---------------------------------------------- #
        players = st.get("players", [])
        for index, row in enumerate(self._player_rows):
            if index >= len(players):
                row.configure(text="")
                continue
            player = players[index]
            if "publicVp" in player:
                vp = player.get("publicVp", 0)
                pieces = player.get("pieces", {})
                cards = f"کارت‌ها: {player.get('resourceCount', 0)} | توسعه: {player.get('devCount', 0)}"
                text = (f"{'⏵ ' if player.get('isCurrent') else ''}{player['name']} — "
                        f"امتیاز عمومی: {vp} | {cards}\n"
                        f"    جاده: {pieces.get('roads', 0)} | شهرک: {pieces.get('settlements', 0)}"
                        f" | شهر: {pieces.get('cities', 0)} | شوالیه: {player.get('knightsPlayed', 0)}"
                        f" | طول جاده: {player.get('roadLength', 0)}")
                badges = []
                if player.get("isLongestRoad"):
                    badges.append("طولانی‌ترین جاده")
                if player.get("isLargestArmy"):
                    badges.append("بزرگترین ارتش")
                if badges:
                    text += " [" + "، ".join(badges) + "]"
                if not player.get("connected", True):
                    text += " (قطع)"
            else:
                text = f"{'⏵ ' if player.get('id') == current else ''}{player.get('name', '')} — در انتظار شروع"
                if not player.get("connected", True):
                    text += " (قطع)"
            row.configure(text=text)

        # ---- development cards ------------------------------------ #
        self.cards_list.delete(0, "end")
        self._card_list = []
        if "devCards" in you:
            playable_turn = (phase == "ACTION" and my_turn
                             and you.get("cardsPlayedThisTurn", 0) == 0)
            for card in you.get("devCards", []):
                card_type = card.get("type")
                bought = card.get("turnBought", 0)
                label = DEV_CARD_FA.get(card_type, card_type)
                if card_type == "victory_point":
                    label += " (۰ امتیاز پنهان؟ +۱)"
                elif bought >= st.get("turnNo", 0):
                    label += " (خریداری‌شده در همین نوبت — قابل بازی نیست)"
                self.cards_list.insert("end", label)
                self._card_list.append(card)
            self.play_card_button.configure(state="normal" if playable_turn and self._card_list else "disabled")
        else:
            self.play_card_button.configure(state="disabled")

        # ---- board ------------------------------------------------ #
        highlight = self._compute_highlights()
        self.board_view.render(st, highlight=highlight,
                               selected_vertex=self.selected_vertex)

        # ---- auto dialogs ----------------------------------------- #
        self._maybe_auto_dialog(st, phase, current, you)

    def _build_pending_frame(self, st, phase, current, my_turn):
        frame = self.pending_frame
        trade = st.get("pendingTrade")
        if phase == "LOBBY":
            tk.Label(frame,
                     text=f"در انتظار پیوستن بازیکنان ({len(st.get('players', []))} از {st.get('numPlayers', '?')})",
                     bg=BG_PANEL, fg=FG_MUTED, font=FONT).pack(fill="x")
            return

        if phase == "DISCARD":
            pending = st.get("discardPending") or {}
            required = pending.get(str(self.me), pending.get(self.me))
            if required:
                tk.Button(frame, text=f"دورریزی {required} کارت…", command=self._open_discard_dialog,
                          bg="#e76f51", fg="white", font=FONT_B, relief="flat",
                          padx=10, pady=4).pack(fill="x", pady=2)
            else:
                tk.Label(frame, text="در انتظار دورریزی سایر بازیکنان…", bg=BG_PANEL,
                         fg=FG_MUTED, font=FONT).pack(fill="x")
            return

        if phase == "ROBBER":
            if my_turn:
                tk.Label(frame, text="روی یک زمین کلیک کنید تا راهزن را منتقل کنید.",
                         bg=BG_PANEL, fg=ACCENT, font=FONT).pack(fill="x")
            else:
                tk.Label(frame, text="در انتظار جابه‌جایی راهزن توسط بازیکن نوبت…",
                         bg=BG_PANEL, fg=FG_MUTED, font=FONT).pack(fill="x")
            return

        if phase == "TRADE_PENDING" and trade:
            proposer = trade.get("proposer")
            receiver = trade.get("receiver")
            tk.Label(frame, text=f"{self._player_name(proposer)} به {self._player_name(receiver)} پیشنهاد می‌دهد:",
                     bg=BG_PANEL, fg=FG_MAIN, font=FONT_B).pack(fill="x")
            tk.Label(frame, text=f"می‌دهد: {_vector_text(trade.get('give'))}  ⟷  می‌گیرد: {_vector_text(trade.get('want'))}",
                     bg=BG_PANEL, fg=ACCENT, font=FONT, wraplength=400).pack(fill="x")
            row = tk.Frame(frame, bg=BG_PANEL)
            row.pack(fill="x", pady=2)
            if receiver == self.me:
                tk.Button(row, text="پذیرش", command=lambda: self._send("ACCEPT_TRADE", {"tradeId": trade["id"]}),
                          bg="#2a9d8f", fg="white", font=FONT_B, relief="flat",
                          padx=12, pady=3).pack(side="right", padx=2)
                tk.Button(row, text="رد", command=lambda: self._send("REJECT_TRADE", {"tradeId": trade["id"]}),
                          bg="#e76f51", fg="white", font=FONT_B, relief="flat",
                          padx=12, pady=3).pack(side="right", padx=2)
            elif proposer == self.me:
                tk.Button(row, text="لغو پیشنهاد",
                          command=lambda: self._send("CANCEL_TRADE", {"tradeId": trade["id"]}),
                          bg="#e76f51", fg="white", font=FONT_B, relief="flat",
                          padx=12, pady=3).pack(side="right", padx=2)
            else:
                tk.Label(row, text="در انتظار پاسخ گیرنده…", bg=BG_PANEL, fg=FG_MUTED,
                         font=FONT).pack(side="right")
            return

        if phase == "CARD_PENDING":
            card = st.get("pendingCard")
            if not my_turn:
                tk.Label(frame, text="در انتظار تکمیل اثر کارت توسعه…", bg=BG_PANEL,
                         fg=FG_MUTED, font=FONT).pack(fill="x")
                return
            if card == "knight":
                tk.Label(frame, text="کارت شوالیه: روی زمین مقصد راهزن کلیک کنید.",
                         bg=BG_PANEL, fg=ACCENT, font=FONT).pack(fill="x")
            elif card == "road_building":
                left = st.get("freeRoadsLeft", 0)
                row = tk.Frame(frame, bg=BG_PANEL)
                row.pack(fill="x")
                tk.Label(row, text=f"ساخت جادهٔ رایگان — باقی‌مانده: {left} (روی یال کلیک کنید)",
                         bg=BG_PANEL, fg=ACCENT, font=FONT).pack(side="right")
                tk.Button(row, text="پایان اثر کارت",
                          command=lambda: self._send("END_CARD_EFFECT"),
                          bg=BG_CARD, fg=FG_MAIN, font=FONT, relief="flat",
                          padx=8, pady=3).pack(side="left")
            elif card == "year_of_plenty":
                tk.Button(frame, text="انتخاب دو واحد منبع…", command=self._open_yop_dialog,
                          bg="#2a9d8f", fg="white", font=FONT_B, relief="flat",
                          padx=10, pady=4).pack(fill="x", pady=2)
            elif card == "monopoly":
                tk.Button(frame, text="انتخاب نوع منبع برای انحصار…", command=self._open_monopoly_dialog,
                          bg="#2a9d8f", fg="white", font=FONT_B, relief="flat",
                          padx=10, pady=4).pack(fill="x", pady=2)
            return

        if phase == "ACTION":
            if my_turn:
                mode = self.mode_var.get()
                hint = {
                    "auto": "خودکار: یال=جاده، تقاطع خالی=شهرک، شهرک خودی=ارتقا به شهر",
                    "road": "حالت جاده: روی یکی از یال‌های زردشده کلیک کنید",
                    "settlement": "حالت شهرک: روی یکی از تقاطع‌های زردشده کلیک کنید",
                    "city": "حالت شهر: روی یکی از شهرک‌های خود کلیک کنید",
                    "route": "حالت مسیر: روی تقاطع مقصد کلیک کنید تا مسیر پیشنهادی محاسبه شود",
                }[mode]
                tk.Label(frame, text=hint, bg=BG_PANEL, fg=FG_MUTED, font=FONT_S,
                         wraplength=400, justify="right").pack(fill="x")
            else:
                tk.Label(frame, text=f"در انتظار اقدام {self._player_name(st.get('currentPlayer'))}…",
                         bg=BG_PANEL, fg=FG_MUTED, font=FONT).pack(fill="x")
            return

        if phase == "FINISHED":
            tk.Label(frame, text=f"برنده: {self._player_name(st.get('winner'))}",
                     bg=BG_PANEL, fg=ACCENT, font=FONT_B).pack(fill="x")
            return

        if phase == "PAUSED":
            tk.Label(frame, text="یکی از بازیکنان قطع شده؛ در انتظار بازگشت یا بازیکن‌ها…",
                     bg=BG_PANEL, fg=FG_MUTED, font=FONT).pack(fill="x")

    def _compute_highlights(self):
        st = self.state
        board = st.get("board")
        result = {"vertices": [], "edges": [], "route": [], "tiles": []}
        if not board:
            return result
        if self.route:
            result["route"] = list(self.route.get("edges") or [])
        if not self._my_turn():
            return result
        phase = st["phase"]
        pid = self.me
        if phase in ("SETUP_FORWARD", "SETUP_REVERSE"):
            if self.selected_vertex is not None:
                result["edges"] = self._free_adjacent_edges(self.selected_vertex)
            return result
        if phase == "ACTION":
            mode = self.mode_var.get()
            if mode == "road":
                result["edges"] = [edge["id"] for edge in board["edges"]
                                   if edge["owner"] is None and self._edge_connected(pid, edge)]
            elif mode == "settlement":
                result["vertices"] = self._legal_settlement_vertices(pid, need_road=True)
            elif mode == "city":
                result["vertices"] = [v["id"] for v in board["vertices"]
                                      if v["building"] and v["building"]["owner"] == pid
                                      and v["building"]["type"] == "settlement"]
            return result
        if phase == "CARD_PENDING" and st.get("pendingCard") == "road_building":
            result["edges"] = [edge["id"] for edge in board["edges"]
                               if edge["owner"] is None and self._edge_connected(pid, edge)]
            return result
        return result

    # ================================================================== #
    # auto-opened modal dialogs
    # ================================================================== #
    def _maybe_auto_dialog(self, st, phase, current, you):
        version = st.get("version")
        key = None
        if phase == "DISCARD":
            pending = st.get("discardPending") or {}
            if pending.get(str(self.me), pending.get(self.me)):
                key = ("discard", version)
        elif phase == "CARD_PENDING" and current == self.me and st.get("pendingCard") == "year_of_plenty":
            key = ("yop", version)
        elif phase == "CARD_PENDING" and current == self.me and st.get("pendingCard") == "monopoly":
            key = ("monopoly", version)
        if key is None or key == self._dialog_key:
            return
        self._dialog_key = key
        if self._dialog_open is not None and self._dialog_open.winfo_exists():
            self._dialog_open.destroy()
        if key[0] == "discard":
            self._open_discard_dialog()
        elif key[0] == "yop":
            self._open_yop_dialog()
        elif key[0] == "monopoly":
            self._open_monopoly_dialog()

    def _open_discard_dialog(self):
        st = self.state
        if not st or st.get("phase") != "DISCARD":
            return
        pending = st.get("discardPending") or {}
        required = pending.get(str(self.me), pending.get(self.me))
        if not required:
            return
        you = st.get("you") or {}
        resources = you.get("resources") or [0] * 5
        dialog = ResourcePicker(
            self, "دورریزی منابع", f"باید دقیقاً {required} کارت منبع دور بریزید:",
            required, resources,
            lambda vector: self._send("DISCARD", {"resources": vector}))
        self._dialog_open = dialog

    def _open_yop_dialog(self):
        st = self.state
        if not st or st.get("phase") != "CARD_PENDING" or st.get("pendingCard") != "year_of_plenty":
            return
        if st.get("currentPlayer") != self.me:
            return
        bank = st.get("bank") or [0] * 5
        dialog = ResourcePicker(
            self, "فراوانی سال", "دو واحد منبع به انتخاب خود دریافت کنید:",
            2, bank, lambda vector: self._send("CHOOSE_RESOURCES", {"resources": vector}))
        self._dialog_open = dialog

    def _open_monopoly_dialog(self):
        st = self.state
        if not st or st.get("phase") != "CARD_PENDING" or st.get("pendingCard") != "monopoly":
            return
        if st.get("currentPlayer") != self.me:
            return
        dialog = tk.Toplevel(self)
        dialog.title("انحصار")
        dialog.configure(bg=BG_PANEL)
        dialog.transient(self)
        dialog.resizable(False, False)
        tk.Label(dialog, text="نوع منبعی را که می‌خواهید همهٔ واحدهای آن را از حریفان بگیرید انتخاب کنید:",
                 bg=BG_PANEL, fg=FG_MAIN, font=FONT_B, wraplength=300,
                 justify="right").pack(padx=14, pady=(12, 8))
        chosen = tk.IntVar(value=0)
        for index, resource in enumerate(RESOURCES):
            tk.Radiobutton(dialog, text=RESOURCE_FA[resource], value=index, variable=chosen,
                           bg=BG_PANEL, fg=FG_MAIN, selectcolor="#1d4ed8",
                           activebackground=BG_PANEL, activeforeground=FG_MAIN,
                           font=FONT, anchor="e").pack(fill="x", padx=14)
        row = tk.Frame(dialog, bg=BG_PANEL)
        row.pack(fill="x", padx=14, pady=10)

        def confirm():
            value = chosen.get()
            dialog.destroy()
            self._send("CHOOSE_RESOURCE", {"resource": value})

        tk.Button(row, text="تأیید", command=confirm, bg="#2a9d8f", fg="white",
                  font=FONT_B, relief="flat", padx=14, pady=4).pack(side="right", padx=2)
        tk.Button(row, text="لغو", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=10, pady=4).pack(side="right", padx=2)
        self._dialog_open = dialog

    # ================================================================== #
    # button actions
    # ================================================================== #
    def _act_roll(self):
        self.selected_vertex = None
        self._send("ROLL_DICE")

    def _act_end_turn(self):
        self.selected_vertex = None
        self._send("END_TURN")

    def _act_buy_card(self):
        self._send("BUY_CARD")

    def _act_play_card(self):
        selection = self.cards_list.curselection()
        if not selection:
            self._set_status("ابتدا یک کارت را از فهرست انتخاب کنید", error=True)
            return
        index = selection[0]
        if index >= len(self._card_list):
            return
        card_type = self._card_list[index].get("type")
        if card_type == "victory_point":
            self._set_status("کارت امتیاز پیروزی بازی نمی‌شود", error=True)
            return
        self._send("PLAY_CARD", {"cardType": card_type})

    def _act_bank_trade_dialog(self):
        st = self.state
        if not st:
            return
        dialog = tk.Toplevel(self)
        dialog.title("مبادلهٔ ۴ به ۱ با بانک")
        dialog.configure(bg=BG_PANEL)
        dialog.transient(self)
        dialog.resizable(False, False)
        tk.Label(dialog, text="۴ واحد از یک منبع بدهید و ۱ واحد از منبع دیگر بگیرید:",
                 bg=BG_PANEL, fg=FG_MAIN, font=FONT_B).pack(padx=14, pady=(12, 8))
        give_var = tk.StringVar(value=RESOURCE_FA[RESOURCES[0]])
        want_var = tk.StringVar(value=RESOURCE_FA[RESOURCES[1]])
        bank = st.get("bank") or [0] * 5
        you = st.get("you") or {}
        resources = you.get("resources") or [0] * 5
        rows = tk.Frame(dialog, bg=BG_PANEL)
        rows.pack(padx=14, pady=4)
        tk.Label(rows, text="می‌دهید (۴ واحد):", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=0, column=0, sticky="e", pady=4)
        tk.Label(rows, text="می‌گیرید (۱ واحد):", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=1, column=0, sticky="e", pady=4)
        names = [f"{RESOURCE_FA[r]} (دارید: {resources[i]} | بانک: {bank[i]})"
                 for i, r in enumerate(RESOURCES)]
        give_box = ttk.Combobox(rows, values=names, state="readonly", width=34)
        want_box = ttk.Combobox(rows, values=names, state="readonly", width=34)
        give_box.current(0)
        want_box.current(1)
        give_box.grid(row=0, column=1, padx=6, pady=4)
        want_box.grid(row=1, column=1, padx=6, pady=4)
        row = tk.Frame(dialog, bg=BG_PANEL)
        row.pack(fill="x", padx=14, pady=(8, 12))

        def confirm():
            give_index = give_box.current()
            want_index = want_box.current()
            if give_index < 0 or want_index < 0:
                return
            dialog.destroy()
            self._send("BANK_TRADE", {"giveType": give_index, "wantType": want_index})

        tk.Button(row, text="تأیید", command=confirm, bg="#2a9d8f", fg="white",
                  font=FONT_B, relief="flat", padx=14, pady=4).pack(side="right", padx=2)
        tk.Button(row, text="لغو", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=10, pady=4).pack(side="right", padx=2)

    def _act_propose_trade_dialog(self):
        st = self.state
        if not st:
            return
        players = [p for p in st.get("players", []) if p["id"] != self.me]
        if not players:
            return
        you = st.get("you") or {}
        resources = you.get("resources") or [0] * 5
        dialog = tk.Toplevel(self)
        dialog.title("پیشنهاد معامله")
        dialog.configure(bg=BG_PANEL)
        dialog.transient(self)
        dialog.resizable(False, False)
        tk.Label(dialog, text="گیرندهٔ پیشنهاد:", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=0, column=0, columnspan=3, sticky="e", padx=14, pady=(12, 2))
        receiver_names = [p["name"] for p in players]
        receiver_box = ttk.Combobox(dialog, values=receiver_names, state="readonly", width=30)
        receiver_box.current(0)
        receiver_box.grid(row=1, column=0, columnspan=3, padx=14, pady=(0, 8), sticky="ew")
        self._trade_give_vars = []
        self._trade_want_vars = []
        tk.Label(dialog, text="شما می‌دهید", bg=BG_PANEL, fg=ACCENT,
                 font=FONT_B).grid(row=2, column=0, padx=8, pady=2)
        tk.Label(dialog, text="دارید", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT_S).grid(row=2, column=1, padx=4)
        tk.Label(dialog, text="شما می‌گیرید", bg=BG_PANEL, fg=ACCENT,
                 font=FONT_B).grid(row=2, column=2, padx=8, pady=2)
        for index, resource in enumerate(RESOURCES):
            tk.Label(dialog, text=RESOURCE_FA[resource], bg=BG_PANEL, fg=FG_MAIN,
                     font=FONT).grid(row=3 + index, column=0, sticky="e", padx=(14, 4), pady=2)
            tk.Label(dialog, text=str(resources[index]), bg=BG_PANEL, fg=FG_MUTED,
                     font=FONT_S).grid(row=3 + index, column=1)
            give_var = tk.IntVar(value=0)
            want_var = tk.IntVar(value=0)
            tk.Spinbox(dialog, from_=0, to=max(0, resources[index]), textvariable=give_var,
                       width=5, font=FONT, justify="center").grid(row=3 + index, column=0,
                                                                  sticky="w", padx=(100, 0))
            tk.Spinbox(dialog, from_=0, to=99, textvariable=want_var, width=5,
                       font=FONT, justify="center").grid(row=3 + index, column=2, sticky="w",
                                                         padx=(8, 0))
            self._trade_give_vars.append(give_var)
            self._trade_want_vars.append(want_var)
        row = tk.Frame(dialog, bg=BG_PANEL)
        row.grid(row=9, column=0, columnspan=3, sticky="ew", padx=14, pady=(8, 12))

        def confirm():
            index = receiver_box.current()
            if index < 0:
                return
            receiver_id = players[index]["id"]
            give = [int(v.get()) for v in self._trade_give_vars]
            want = [int(v.get()) for v in self._trade_want_vars]
            if sum(give) <= 0 or sum(want) <= 0:
                self._set_status("مجموع هر دو طرف معامله باید مثبت باشد", error=True)
                return
            dialog.destroy()
            self._send("PROPOSE_TRADE", {"receiverId": receiver_id, "give": give, "want": want})

        tk.Button(row, text="ارسال پیشنهاد", command=confirm, bg="#2a9d8f", fg="white",
                  font=FONT_B, relief="flat", padx=14, pady=4).pack(side="right", padx=2)
        tk.Button(row, text="لغو", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=10, pady=4).pack(side="right", padx=2)

    def _act_longest_road(self):
        self._send("LONGEST_ROAD", {}, kind="LONGEST_ROAD")

    def _act_leaderboard(self):
        self._send("LEADERBOARD", {"k": 20}, kind="LEADERBOARD")

    def _act_report_dialog(self):
        dialog = tk.Toplevel(self)
        dialog.title("گزارش مسابقات")
        dialog.configure(bg=BG_PANEL)
        dialog.transient(self)
        dialog.resizable(False, False)
        tk.Label(dialog, text="ملاک مرتب‌سازی:", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=0, column=0, sticky="e", padx=(14, 6), pady=(12, 4))
        criterion = ttk.Combobox(dialog, values=["زمان پایان مسابقه", "مدت مسابقه"],
                                 state="readonly", width=22)
        criterion.current(0)
        criterion.grid(row=0, column=1, columnspan=2, pady=(12, 4), padx=(0, 14))
        tk.Label(dialog, text="از (اختیاری):", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=1, column=0, sticky="e", padx=(14, 6), pady=4)
        start_entry = tk.Entry(dialog, width=20, font=FONT)
        start_entry.grid(row=1, column=1, columnspan=2, sticky="w", pady=4)
        tk.Label(dialog, text="تا (اختیاری):", bg=BG_PANEL, fg=FG_MUTED,
                 font=FONT).grid(row=2, column=0, sticky="e", padx=(14, 6), pady=4)
        end_entry = tk.Entry(dialog, width=20, font=FONT)
        end_entry.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
        tk.Label(dialog, text="ورودی‌ها زمان یونیکس (ثانیه) یا خالی برای بی‌نهایت هستند.",
                 bg=BG_PANEL, fg=FG_MUTED, font=FONT_S).grid(row=3, column=0, columnspan=3,
                                                              padx=14, pady=2)
        row = tk.Frame(dialog, bg=BG_PANEL)
        row.grid(row=4, column=0, columnspan=3, sticky="ew", padx=14, pady=(8, 12))

        def confirm():
            payload = {"criterion": "duration" if criterion.current() == 1 else "end"}
            start_text = start_entry.get().strip()
            end_text = end_entry.get().strip()
            try:
                payload["start"] = float(start_text) if start_text else 0.0
                payload["end"] = float(end_text) if end_text else None
            except ValueError:
                self._set_status("مقدار زمان نامعتبر است", error=True)
                return
            dialog.destroy()
            self._send("REPORT", payload, kind="REPORT")

        tk.Button(row, text="نمایش گزارش", command=confirm, bg="#2a9d8f", fg="white",
                  font=FONT_B, relief="flat", padx=14, pady=4).pack(side="right", padx=2)
        tk.Button(row, text="لغو", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=10, pady=4).pack(side="right", padx=2)

    # ================================================================== #
    # board click handling
    # ================================================================== #
    def _on_mode_change(self):
        if self.state:
            self.board_view.render(self.state, highlight=self._compute_highlights(),
                                   selected_vertex=self.selected_vertex)

    def _on_board_click(self, event):
        st = self.state
        if not st or not st.get("board"):
            return
        phase = st.get("phase")
        if self.me is None or not self._connected:
            return
        x, y = event.x, event.y
        view = self.board_view

        # phases where the click target is a tile --------------------- #
        knight_pending = (phase == "CARD_PENDING" and st.get("pendingCard") == "knight"
                          and st.get("currentPlayer") == self.me)
        if (phase == "ROBBER" and st.get("currentPlayer") == self.me) or knight_pending:
            tile_id = view.tile_at(x, y, max_pixels=20)
            if tile_id is None:
                self._set_status("روی یکی از زمین‌ها کلیک کنید", error=True)
                return
            self._choose_robber_move(tile_id)
            return

        if st.get("currentPlayer") != self.me:
            if self._connected:
                self._set_status("اکنون نوبت شما نیست")
            return

        board = st["board"]
        vertices = board["vertices"]

        if phase in ("SETUP_FORWARD", "SETUP_REVERSE"):
            vid = view.nearest_vertex(x, y, max_pixels=22)
            if vid is not None:
                vertex = vertices[vid]
                if vertex["building"] is None and all(
                        vertices[n]["building"] is None for n in vertex["neighbors"]):
                    self.selected_vertex = vid
                    self._set_status("تقاطع انتخاب شد؛ روی یکی از یال‌های زرد مجاور کلیک کنید")
                    self._refresh_board_only()
                else:
                    self._set_status("این تقاطع برای ساخت شهرک مجاز نیست (اشغال یا مجاور سازه)", error=True)
                return
            eid = view.nearest_edge(x, y, max_pixels=16)
            if eid is not None:
                if self.selected_vertex is None:
                    self._set_status("ابتدا یک تقاطع آزاد را انتخاب کنید", error=True)
                    return
                edge = self.e_by_id[eid]
                if edge["owner"] is not None:
                    self._set_status("این یال قبلاً جاده دارد", error=True)
                    return
                if self.selected_vertex not in (edge["a"], edge["b"]):
                    self._set_status("یال انتخابی باید به تقاطع انتخاب‌شده متصل باشد", error=True)
                    return
                vertex_id = self.selected_vertex
                self.selected_vertex = None
                self._send("PLACE_INITIAL", {"vertexId": vertex_id, "edgeId": eid})
            return

        if phase == "ACTION":
            mode = self.mode_var.get()
            vid = view.nearest_vertex(x, y, max_pixels=20)
            eid = view.nearest_edge(x, y, max_pixels=16) if vid is None else None

            if mode == "route":
                if vid is None:
                    self._set_status("روی یک تقاطع کلیک کنید", error=True)
                    return
                self.selected_vertex = vid
                self._send("SUGGEST_ROUTE", {"vertexId": vid}, kind="ROUTE")
                self._refresh_board_only()
                return
            if mode == "road":
                eid = view.nearest_edge(x, y, max_pixels=20)
                if eid is None:
                    self._set_status("روی یک یال کلیک کنید", error=True)
                    return
                self._send("BUILD_ROAD", {"edgeId": eid})
                return
            if mode == "settlement":
                if vid is None:
                    self._set_status("روی یک تقاطع کلیک کنید", error=True)
                    return
                self._send("BUILD_SETTLEMENT", {"vertexId": vid})
                return
            if mode == "city":
                if vid is None:
                    self._set_status("روی یکی از شهرک‌های خود کلیک کنید", error=True)
                    return
                self._send("UPGRADE_CITY", {"vertexId": vid})
                return

            # auto mode
            if vid is not None:
                building = vertices[vid]["building"]
                if building and building["owner"] == self.me and building["type"] == "settlement":
                    self._send("UPGRADE_CITY", {"vertexId": vid})
                elif building is None:
                    self._send("BUILD_SETTLEMENT", {"vertexId": vid})
                else:
                    self._set_status("این تقاطع متعلق به شما نیست", error=True)
            elif eid is not None:
                self._send("BUILD_ROAD", {"edgeId": eid})
            return

        if phase == "CARD_PENDING" and st.get("pendingCard") == "road_building":
            eid = view.nearest_edge(x, y, max_pixels=20)
            if eid is None:
                self._set_status("روی یک یال کلیک کنید", error=True)
                return
            self._send("BUILD_ROAD", {"edgeId": eid})
            return

        self._set_status("در این فاز کلیک روی نقشه کاربردی ندارد")

    def _refresh_board_only(self):
        if self.state:
            self.board_view.render(self.state, highlight=self._compute_highlights(),
                                   selected_vertex=self.selected_vertex)

    def _choose_robber_move(self, tile_id):
        st = self.state
        board = st["board"]
        tile = board["tiles"][tile_id]
        if tile_id == board.get("robberTile"):
            self._set_status("راهزن باید به زمین دیگری منتقل شود", error=True)
            return
        victims = []
        for vid in tile["vertices"]:
            building = board["vertices"][vid]["building"]
            if building and building["owner"] != self.me:
                owner = building["owner"]
                if owner in victims:
                    continue
                player = next((p for p in st.get("players", []) if p["id"] == owner), None)
                if player and player.get("resourceCount", 0) > 0:
                    victims.append(owner)
        if not victims:
            self._send("MOVE_ROBBER", {"tileId": tile_id, "victimId": None})
            return
        if len(victims) == 1:
            self._send("MOVE_ROBBER", {"tileId": tile_id, "victimId": victims[0]})
            return

        dialog = tk.Toplevel(self)
        dialog.title("انتخاب قربانی")
        dialog.configure(bg=BG_PANEL)
        dialog.transient(self)
        dialog.resizable(False, False)
        tk.Label(dialog, text="از کدام بازیکن روی این زمین کارت بدزدیم؟", bg=BG_PANEL,
                 fg=FG_MAIN, font=FONT_B).pack(padx=14, pady=(12, 6))

        def choose(victim_id):
            dialog.destroy()
            self._send("MOVE_ROBBER", {"tileId": tile_id, "victimId": victim_id})

        for victim in victims:
            tk.Button(dialog, text=self._player_name(victim), command=lambda v=victim: choose(v),
                      bg=BG_CARD, fg=FG_MAIN, font=FONT, relief="flat",
                      padx=14, pady=4).pack(fill="x", padx=14, pady=2)
        tk.Button(dialog, text="بدون سرقت", command=lambda: choose(None), bg=BG_CARD,
                  fg=FG_MAIN, font=FONT, relief="flat", padx=14, pady=4).pack(fill="x", padx=14, pady=(2, 12))

    # ================================================================== #
    # response viewers
    # ================================================================== #
    def _show_route(self, data):
        if not isinstance(data, dict):
            return
        bfs = data.get("bfs") or {}
        dijkstra = data.get("dijkstra") or {}
        lines = []
        chosen_edges = None
        if bfs.get("reachable"):
            lines.append(f"BFS: {bfs.get('newRoads')} جادهٔ جدید، وزن کل {bfs.get('totalWeight')}")
            chosen_edges = bfs.get("edges")
        else:
            lines.append("BFS: مقصد از شبکهٔ شما قابل دسترسی نیست")
        if dijkstra.get("reachable"):
            lines.append(f"Dijkstra: {dijkstra.get('newRoads')} جادهٔ جدید، کمینه وزن ساخت {dijkstra.get('totalWeight')}")
            chosen_edges = dijkstra.get("edges")
        else:
            lines.append("Dijkstra: مقصد از شبکهٔ شما قابل دسترسی نیست")
        self._set_status(" | ".join(lines))
        if chosen_edges:
            self.route = {"edges": list(chosen_edges)}
            self.route_version = self.state.get("version") if self.state else None
        else:
            self.route = None
            self.route_version = None
        self._refresh_board_only()

    def _show_longest_road(self, data):
        if not isinstance(data, dict):
            return
        pid = data.get("playerId")
        length = data.get("length", 0)
        self._set_status(f"طولانی‌ترین مسیر پیوستهٔ {self._player_name(pid)}: {length} یال")
        self.route = {"edges": list(data.get("edges") or [])}
        self.route_version = self.state.get("version") if self.state else None
        self._refresh_board_only()

    def _show_leaderboard(self, data):
        dialog = tk.Toplevel(self)
        dialog.title("جدول رتبه‌بندی")
        dialog.configure(bg=BG_PANEL)
        dialog.geometry("560x340")
        dialog.transient(self)
        columns = ("rank", "name", "matches", "wins", "points")
        tree = ttk.Treeview(dialog, columns=columns, show="headings", height=10)
        for column, heading, width in (("rank", "رتبه", 50), ("name", "بازیکن", 140),
                                       ("matches", "مسابقات", 80), ("wins", "بردها", 70),
                                       ("points", "مجموع امتیاز", 90)):
            tree.heading(column, text=heading)
            tree.column(column, width=width, anchor="center")
        for entry in data or []:
            profile = entry.get("profile") or {}
            tree.insert("", "end", values=(entry.get("rank"), profile.get("name"),
                                           profile.get("matches"), profile.get("wins"),
                                           profile.get("totalPoints")))
        tree.pack(fill="both", expand=True, padx=10, pady=10)
        if not data:
            tk.Label(dialog, text="هنوز مسابقه‌ای ثبت نشده است", bg=BG_PANEL, fg=FG_MUTED,
                     font=FONT).pack(pady=4)
        tk.Button(dialog, text="بستن", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=14, pady=4).pack(pady=(0, 10))

    def _show_report(self, data):
        dialog = tk.Toplevel(self)
        dialog.title("گزارش مسابقات")
        dialog.configure(bg=BG_PANEL)
        dialog.geometry("720x420")
        dialog.transient(self)
        text = tk.Text(dialog, bg="#081a30", fg=FG_MAIN, font=FONT, relief="flat",
                       wrap="word")
        scroll = tk.Scrollbar(dialog, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)
        records = data or []
        text.insert("end", f"تعداد نتایج: {len(records)}\n\n")
        for record in records:
            names = {}
            for key, value in (record.get("names") or {}).items():
                try:
                    names[int(key)] = value
                except (TypeError, ValueError):
                    names[key] = value

            def name_of(pid, names=names):
                if pid is None:
                    return "—"
                return names.get(pid, names.get(str(pid), f"بازیکن {pid}"))

            winner = record.get("winner")
            points = record.get("finalPoints") or {}
            points_text = "، ".join(
                f"{name_of(pid)}: {pts}" for pid, pts in points.items())
            start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.get("startTime", 0)))
            end = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.get("endTime", 0)))
            text.insert("end", f"مسابقهٔ {record.get('matchId')} — پایان: {end}\n")
            text.insert("end", f"   برنده: {name_of(winner)} | امتیازها: {points_text}\n")
            text.insert("end", f"   آغاز: {start} | "
                               f"مدت: {record.get('duration', 0):.1f} ثانیه | "
                               f"معاملات: {record.get('tradeCount', 0)} | "
                               f"نوبت‌ها: {record.get('turnCount', 0)}\n\n")
        text.configure(state="disabled")
        tk.Button(dialog, text="بستن", command=dialog.destroy, bg=BG_CARD, fg=FG_MAIN,
                  font=FONT, relief="flat", padx=14, pady=4).pack(side="bottom", pady=8)

    # ================================================================== #
    def _on_window_close(self):
        if self._inbox_timer is not None:
            try:
                self.after_cancel(self._inbox_timer)
            except tk.TclError:
                pass
        if self.client is not None:
            self.client.close()
        self.destroy()


def launch(host="127.0.0.1", port=5050, name="Player"):
    app = CatanApp(host=host, port=port, name=name)
    app.mainloop()
