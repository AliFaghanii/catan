"""Smoke test for the Tkinter GUI: drives one real GUI client against a local
server plus three bots, clicking on the board through the canvas transforms.

Run:  python tools/gui_smoke.py
"""

import os
import sys
import threading
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from client.gui import CatanApp  # noqa: E402
from server.app import CatanServer  # noqa: E402
from tools.bot_client import Bot  # noqa: E402

WOOD, BRICK, WHEAT, WOOL, ORE = 0, 1, 2, 3, 4


def pump(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.update()
        time.sleep(0.005)


def wait_for(app, predicate, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def click_world(app, x, y):
    view = app.board_view
    sx, sy = view._to_screen(x, y)
    app._on_board_click(SimpleNamespace(x=sx, y=sy))


def main():
    data_dir = os.path.join(ROOT, "data_smoke")
    server = CatanServer(host="127.0.0.1", port=0, num_players=4,
                         data_dir=data_dir, seed=5, verbose=False)
    threading.Thread(target=server.start, daemon=True).start()
    server.ready.wait(5)

    app = CatanApp(host="127.0.0.1", port=server.port, name="GuiPlayer")
    errors = []
    app.report_callback_exception = lambda *exc: errors.append(exc)
    app.update()

    assert wait_for(app, lambda: app.me is not None and app.state is not None), "no welcome/state"
    bots = [Bot("127.0.0.1", server.port, f"Bot{i}", delay=0.0, seed=i) for i in range(3)]
    for bot in bots:
        bot.connect()
    assert wait_for(app, lambda: app.state and app.state.get("phase") == "SETUP_FORWARD"), "setup did not start"

    # ---- setup clicks -------------------------------------------------- #
    setup_done = False
    end = time.time() + 15
    while time.time() < end:
        app.update()
        st = app.state
        if not st:
            time.sleep(0.01)
            continue
        if st.get("phase") not in ("SETUP_FORWARD", "SETUP_REVERSE"):
            setup_done = True
            break
        if st.get("currentPlayer") == app.me:
            board = st["board"]
            vertices = board["vertices"]
            chosen = None
            for vertex in vertices:
                if vertex["building"] is not None:
                    continue
                if any(vertices[n]["building"] is not None for n in vertex["neighbors"]):
                    continue
                edges = [e for e in board["edges"]
                         if e["owner"] is None and (e["a"] == vertex["id"] or e["b"] == vertex["id"])]
                if edges:
                    chosen = (vertex, edges[0])
                    break
            assert chosen, "no legal setup spot"
            vertex, edge = chosen
            before = st["version"]
            click_world(app, vertex["x"], vertex["y"])
            pump(app, 0.05)
            assert app.selected_vertex == vertex["id"], "vertex was not selected"
            other = vertices[edge["b"] if edge["a"] == vertex["id"] else edge["a"]]
            click_world(app, (vertex["x"] + other["x"]) / 2.0, (vertex["y"] + other["y"]) / 2.0)
            assert wait_for(app, lambda: app.state["version"] != before), "setup placement failed"
            pump(app, 0.15)
        else:
            pump(app, 0.02)
    assert setup_done, "setup did not finish in the GUI test"
    print("setup finished; phase =", app.state["phase"])

    # ---- a few normal turns through the GUI ---------------------------- #
    for _ in range(30):
        app.update()
        st = app.state
        if not st:
            continue
        phase = st.get("phase")
        if phase in ("ACTION",) and st.get("currentPlayer") == app.me:
            # exercise route suggestion once
            if app.route is None and app.mode_var.get() != "route":
                app.mode_var.set("route")
                board = st["board"]
                own = [v for v in board["vertices"]
                       if v["building"] and v["building"]["owner"] == app.me]
                if own:
                    click_world(app, own[0]["x"], own[0]["y"])
                    pump(app, 0.2)
                app.mode_var.set("auto")
            app._act_end_turn()
            pump(app, 0.25)
        elif phase == "WAIT_ROLL" and st.get("currentPlayer") == app.me:
            app._act_roll()
            pump(app, 0.25)
        elif phase == "DISCARD":
            pending = st.get("discardPending") or {}
            required = pending.get(str(app.me), pending.get(app.me))
            if required:
                dialog = app._dialog_open
                if dialog is not None and dialog.winfo_exists():
                    dialog._ok()
                pump(app, 0.25)
            else:
                pump(app, 0.05)
        elif phase == "ROBBER" and st.get("currentPlayer") == app.me:
            board = st["board"]
            current = board.get("robberTile", 0)
            target = (current + 1) % len(board["tiles"])
            tile = board["tiles"][target]
            click_world(app, tile["x"], tile["y"])
            pump(app, 0.25)
        elif phase == "CARD_PENDING" and st.get("currentPlayer") == app.me:
            card = st.get("pendingCard")
            dialog = app._dialog_open
            if card in ("year_of_plenty", "monopoly") and dialog is not None and dialog.winfo_exists():
                if card == "year_of_plenty":
                    dialog._ok()
                else:
                    dialog.destroy()
                    app._send("CHOOSE_RESOURCE", {"resource": WOOD})
            elif card == "road_building":
                app._send("END_CARD_EFFECT")
            elif card == "knight":
                board = st["board"]
                current = board.get("robberTile", 0)
                tile = board["tiles"][(current + 1) % len(board["tiles"])]
                click_world(app, tile["x"], tile["y"])
            pump(app, 0.25)
        else:
            pump(app, 0.05)
        if server.game.turn_no >= 14:
            break

    app.update()
    print("turns reached:", server.game.turn_no, "phase:", server.game.phase)
    print("route highlighted:", app.route is not None)
    print("events logged lines:", int(app.log_text.index("end-1c").split(".")[0]))
    print("gui callback errors:", errors)

    app._on_window_close()
    server.stop()
    for bot in bots:
        bot.close()
    assert not errors, errors
    print("GUI SMOKE OK")


if __name__ == "__main__":
    main()
