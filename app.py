"""Веб-интерфейс и локальный узел LotChain."""

import argparse
import http.client
import json
import secrets
import sqlite3
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, g, jsonify, render_template, request, session, url_for
from waitress import create_server

from chain import Chain, IntegrityError, encode
from contracts import ACCOUNTS, ACTIONS, SELLER, VALIDATOR, Rejected

ROOT = Path(__file__).resolve().parent
FIELDS = {
    "mint": "name vin year mileage city case value symbol supply",
    "open": "asset quantity start step duration",
    "bid": "auction amount",
    "close": "auction",
    "list": "asset quantity price",
    "gift": "asset to quantity",
    "buy": "offer quantity",
    "cancel": "offer",
    "redeem": "asset",
}
TEXT_FIELDS = {"name", "vin", "city", "case", "symbol", "to"}
MESSAGES = {
    "mint": "NFT и доли выпущены",
    "open": "Аукцион открыт",
    "bid": "Ставка принята",
    "close": "Торги завершены",
    "list": "Предложение опубликовано",
    "gift": "Доли переданы",
    "buy": "Доли зачислены в портфель",
    "cancel": "Доли возвращены в портфель",
    "redeem": "NFT зачислен в портфель",
}


def parse_args(action, form):
    args = {}
    for key in FIELDS[action].split():
        value = form.get(key, "").strip()
        if key in TEXT_FIELDS:
            args[key] = value
        else:
            if key == "amount":
                value = "".join(value.split())
            if not value.isascii() or not value.isdecimal() or len(value) > 15:
                raise Rejected("Проверьте числовые поля. Нужны целые неотрицательные числа.")
            args[key] = int(value)
    return args


def fmt(number):
    if isinstance(number, float):
        return f"{number:,.2f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")
    return f"{number:,}".replace(",", " ")


def percent(amount, total):
    return f"{amount * 100 / total:.4f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def create_app(directory=ROOT / "instance", *, clock=time.time):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=32_768,
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
    )
    app.json.ensure_ascii = False
    chain = Chain(directory, clock=clock)
    app.config["SESSION_COOKIE_NAME"] = "lotchain_" + chain.blocks[0]["hash"][:12]
    app.extensions["chain"] = chain
    app.jinja_env.filters.update(
        num=fmt,
        pct=percent,
        code=lambda x: f"{x:03d}",
        stamp=lambda x, form="%d.%m.%Y %H:%M": datetime.fromtimestamp(x).strftime(form),
        initials=lambda x: "".join(part[0] for part in x.replace("«", "").split()[:2]),
        short=lambda x: f"{x[:8]}…{x[-6:]}",
    )
    app.jinja_env.globals.update(
        users={k: v[0] for k, v in ACCOUNTS.items()},
        seller=SELLER,
        actions=ACTIONS,
        actor_name=lambda k: "Валидатор" if k == VALIDATOR else ACCOUNTS[k][0],
        public=chain.public,
        min=min,
        max=max,
    )

    @app.before_request
    def load():
        if request.endpoint == "static":
            return
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(24)
        g.user = session.get("user", "georgiy")
        if request.method == "POST" and (
            request.form.get("user") != g.user or request.form.get("csrf") != session["csrf"]
        ):
            return jsonify(error="Профиль или сеанс изменился. Обновите страницу.", stale=True), 403
        g.state, g.blocks, g.now = chain.snapshot()
        g.tip = g.blocks[-1]["hash"]

    @app.context_processor
    def context():
        return {
            "state": g.state,
            "user": g.user,
            "bank": g.user == SELLER,
            "now": g.now,
            "tip": g.tip,
            "blocks": g.blocks,
            "csrf": session["csrf"],
        }

    @app.after_request
    def headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.errorhandler(Rejected)
    def invalid(exc):
        return jsonify(error=str(exc), stale=request.form.get("tip") != chain.blocks[-1]["hash"]), 409

    @app.errorhandler(IntegrityError)
    @app.errorhandler(sqlite3.DatabaseError)
    def damaged(exc):
        app.logger.error("Ошибка журнала блоков: %s", exc)
        return jsonify(error="Ошибка проверки цепочки. " + str(exc)), 503

    @app.get("/")
    @app.get("/lots/<int:uid>")
    def lot(uid=None):
        auctions = g.state.auctions
        if uid is None:
            current = [a.id for a in auctions.values() if a.closed is None]
            if not auctions:
                return render_template("auctions.html", page="auctions")
            uid = max(current or auctions)
        auction = auctions.get(uid)
        if not auction:
            abort(404)
        return render_template("lot.html", page="auctions", a=auction, car=g.state.assets[auction.asset])

    @app.get("/auctions")
    def auctions():
        return render_template("auctions.html", page="auctions")

    @app.get("/portfolio")
    def portfolio():
        return render_template("portfolio.html", page="portfolio")

    @app.get("/market")
    def market():
        offers = sorted(g.state.offers.values(), key=lambda o: (o.asset, o.price))
        return render_template("market.html", page="market", offers=offers)

    @app.get("/chain")
    def explorer():
        size = sum(len(encode(b)) for b in g.blocks)
        return render_template("chain.html", page="explorer", size=size)

    @app.get("/chain/export")
    def export():
        chain.verify()
        return app.response_class(
            encode(g.blocks),
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=lotchain.json"},
        )

    @app.get("/api/status")
    def status():
        return jsonify(tip=g.tip, time=g.now, user=g.user, network=g.blocks[0]["hash"])

    @app.get("/api/verify")
    def verify():
        count = chain.verify()
        return jsonify(message=f"Проверено блоков: {count}. Подписи, хеши и балансы совпадают.")

    @app.post("/profile")
    def switch():
        target = request.form.get("target")
        if target not in ACCOUNTS:
            raise Rejected("Такого профиля нет.")
        session["user"] = target
        return jsonify(message=f"Выбран профиль «{ACCOUNTS[target][0]}»")

    @app.post("/tx/<action>")
    def submit(action):
        if action not in FIELDS:
            abort(404)
        args = parse_args(action, request.form)
        block = chain.submit(g.user, action, args, request.form.get("tip", ""))
        target = None
        if action == "open":
            target = url_for("lot", uid=len(g.state.auctions) + 1)
        elif action in ("bid", "close"):
            target = url_for("lot", uid=args["auction"])
        elif action in ("mint", "gift", "redeem"):
            target = url_for("portfolio")
        elif action == "list":
            target = url_for("market")
        return jsonify(
            message=f"{MESSAGES[action]}. Блок № {block['height']}", target=target, hash=block["hash"]
        )

    return app


def running_here(port, network):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/api/status")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(1024)).get("network") == network
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Локальный узел LotChain")
    parser.add_argument("--data", type=Path, default=ROOT / "instance")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--new-demo", action="store_true", help="Новая сеть в отдельной папке")
    args = parser.parse_args()
    if args.new_demo:
        args.data.mkdir(parents=True, exist_ok=True)
        args.data = Path(tempfile.mkdtemp(prefix="demo-", dir=args.data))
    app = create_app(args.data)
    if args.browser and args.port and running_here(args.port, app.extensions["chain"].blocks[0]["hash"]):
        webbrowser.open(f"http://127.0.0.1:{args.port}/")
        return
    server = create_server(app, host="127.0.0.1", port=args.port, threads=8)
    url = f"http://127.0.0.1:{server.effective_port}/"
    print(f"LotChain   {url}   Для остановки нажмите Ctrl+C.", flush=True)
    print(f"Каталог данных: {args.data}", flush=True)
    stop = threading.Event()

    def settle_expired():
        while not stop.wait(1):
            try:
                app.extensions["chain"].settle()
            except (IntegrityError, sqlite3.DatabaseError):
                app.logger.exception("Ошибка при завершении торгов")
                return

    threading.Thread(target=settle_expired, daemon=True).start()
    if args.browser:
        webbrowser.open(url)
    try:
        server.run()
    finally:
        stop.set()
        server.close()


if __name__ == "__main__":
    main()
