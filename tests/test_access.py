"""
Tests for who may use the console (access.py): the app's own window is
never asked to sign in; a web browser is, once that is switched on.

    python -m unittest tests.test_access          (from the TVV Man folder)

They run a bare page behind the same gate the console uses, with its data
folder in a scratch place.
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="tvv-access-")
atexit.register(shutil.rmtree, HOME, True)          # the scratch folder goes when the run ends
os.environ["TVVMAN_HOME"] = HOME                     # before anything reads where the data folder is
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flask import Flask, jsonify                      # noqa: E402
import access                                         # noqa: E402
import app_settings                                   # noqa: E402

app = Flask("test")
access.install(app, access.LOGIN_PAGE)
for rule in ("/", "/api/info", "/api/settings", "/api/quit", "/api/channels", "/api/channels/<name>/schedule",
             "/api/channels/<name>/config/env", "/api/channels/<name>/page/layout"):
    app.add_url_rule(rule, rule, lambda **kw: jsonify(ok=True, sees=[c for c in ("one", "two") if access.can_see(c)]),
                     methods=["GET", "POST", "PUT"])

PASSWORD = "a long enough one"


def web_sign_in(on: bool, roots=()):
    settings = dict(app_settings.load_file(), web_console=on, media_roots=list(roots))
    app_settings.SETTINGS_PATH.write_text(json.dumps(settings), encoding="utf-8")


class Access(unittest.TestCase):
    def setUp(self):
        for name in list(access.load_users()):
            access.delete_user(name)
        access._failures.clear()
        self.token = access.new_app_token()
        self.assertEqual(access.save_user("boss", PASSWORD, admin=True), "")
        self.assertEqual(access.save_user("guest", PASSWORD, channels=["one"]), "")
        web_sign_in(True)

    def sign_in(self, name, password=PASSWORD):
        client = app.test_client()
        return client, client.post("/api/login", json={"name": name, "password": password})

    def test_switched_off_nothing_is_asked(self):
        web_sign_in(False)
        client = app.test_client()
        self.assertEqual(client.get("/api/settings").status_code, 200)
        self.assertEqual(client.post("/api/quit").status_code, 200)
        self.assertEqual(client.post("/api/login", json={"name": "boss", "password": PASSWORD}).status_code, 403)

    def test_switched_off_the_console_is_for_this_machine_only(self):
        web_sign_in(False)
        client = app.test_client()
        # Another site open in the same browser can't act on the console...
        for headers in ({"Origin": "https://elsewhere.example"}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(client.post("/api/quit", headers=headers).status_code, 403, headers)
        self.assertEqual(client.post("/api/quit", headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"}).status_code, 200)
        # ...nor read it by pointing its own name at this machine...
        self.assertEqual(client.get("/api/channels", headers={"Host": "elsewhere.example:9191"}).status_code, 403)
        for host in ("127.0.0.1:9191", "[::1]:9191", "192.168.1.20:9191", "localhost"):
            self.assertEqual(client.get("/api/channels", headers={"Host": host}).status_code, 200, host)
        # ...and nothing comes in through a tunnel without signing in.
        for header in ("CF-Connecting-IP", "X-Forwarded-For"):
            answer = client.get("/api/settings", headers={header: "203.0.113.9"})
            self.assertEqual(answer.status_code, 403, header)
            self.assertIn("Allow signing in", answer.get_json()["error"])

    def test_switched_off_another_device_needs_the_apps_token(self):
        # CONSOLE_HOST opens the port to the network; that must not open the console with it.
        web_sign_in(False)
        lan = app.test_client()
        lan.environ_base["REMOTE_ADDR"] = "192.168.1.30"
        answer = lan.get("/api/settings", headers={"Host": "192.168.1.20:9090"})
        self.assertEqual(answer.status_code, 403)
        self.assertIn("another device", answer.get_json()["error"])
        self.assertEqual(lan.get("/api/settings", headers={"Host": "192.168.1.20:9090", access.APP_HEADER: self.token}).status_code, 200)
        # Switched on, the same device signs in like any browser.
        web_sign_in(True)
        self.assertEqual(lan.post("/api/login", json={"name": "boss", "password": PASSWORD}).status_code, 200)
        self.assertEqual(lan.get("/api/settings").status_code, 200)

    def test_through_the_tunnel_cookies_are_secure(self):
        tunnel = {"Host": "console.example", "CF-Connecting-IP": "203.0.113.9", "CF-Visitor": '{"scheme":"https"}'}
        client = app.test_client()
        answer = client.post("/api/login", json={"name": "boss", "password": PASSWORD}, headers=tunnel)
        self.assertEqual(answer.status_code, 200)
        self.assertIn("Secure", answer.headers["Set-Cookie"])
        self.assertEqual(client.get("/api/settings", headers=tunnel).status_code, 200)     # signed in, the name is fine
        _, here = self.sign_in("boss")
        self.assertNotIn("Secure", here.headers["Set-Cookie"])                             # plain http on this machine

    def test_a_browser_must_sign_in(self):
        client = app.test_client()
        self.assertEqual(client.get("/api/channels").status_code, 401)
        self.assertEqual(client.get("/").status_code, 302)
        self.assertEqual(client.get("/login").status_code, 200)
        self.assertFalse(client.get("/api/session").get_json()["signed_in"])

    def test_the_app_never_signs_in(self):
        client = app.test_client()
        self.assertEqual(client.get("/api/settings", headers={access.APP_HEADER: self.token}).status_code, 200)
        self.assertEqual(client.get("/api/settings", headers={access.APP_HEADER: "wrong"}).status_code, 401)
        self.assertEqual(client.get(f"/?app={self.token}").status_code, 302)       # keeps the token as a cookie
        self.assertEqual(client.get("/api/settings").status_code, 200)
        self.assertTrue(client.get("/api/session").get_json()["app"])
        access.new_app_token()                                                      # TVV Man restarted
        self.assertEqual(client.get("/api/settings").status_code, 401)

    def test_an_administrator(self):
        client, answer = self.sign_in("Boss")                                       # capitals don't matter
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(client.get("/api/settings").status_code, 200)
        self.assertEqual(client.get("/api/channels").get_json()["sees"], ["one", "two"])

    def test_an_account_limited_to_its_channels(self):
        client, _ = self.sign_in("guest")
        self.assertEqual(client.get("/api/channels").get_json()["sees"], ["one"])
        self.assertEqual(client.get("/api/channels/one/schedule").status_code, 200)
        self.assertEqual(client.put("/api/channels/one/schedule", json={}).status_code, 200)
        for method, path in (("get", "/api/channels/two/schedule"), ("get", "/api/settings"), ("post", "/api/quit"),
                             ("get", "/api/users"), ("get", "/api/channels/one/config/env"),
                             ("put", "/api/channels/one/config/env"), ("post", "/api/channels/one/page/layout"),
                             ("post", "/api/channels")):
            self.assertEqual(getattr(client, method)(path, json={}).status_code, 403, path)
        access.save_user("guest", channels=["one"], may_create=True)
        self.assertEqual(client.post("/api/channels", json={}).status_code, 200)

    def test_media_folders(self):
        allowed = Path(HOME) / "media"
        (allowed / "Show").mkdir(parents=True, exist_ok=True)
        web_sign_in(True, [str(allowed)])
        client, _ = self.sign_in("guest")
        with client:
            client.get("/api/info")
            self.assertTrue(access.media_allowed(allowed / "Show"))
            self.assertFalse(access.media_allowed(allowed.parent))
            self.assertFalse(access.media_allowed(allowed / ".." / ".."))
        boss, _ = self.sign_in("boss")
        with boss:
            boss.get("/api/info")
            self.assertTrue(access.media_allowed("/"))

    def test_requests_from_another_site_are_refused(self):
        client, _ = self.sign_in("boss")
        self.assertEqual(client.post("/api/quit", headers={"Origin": "https://elsewhere.example"}).status_code, 403)
        self.assertEqual(client.post("/api/quit", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        self.assertEqual(client.post("/api/quit", headers={"Origin": "http://localhost"}).status_code, 200)

    def test_wrong_passwords_lock_for_a_while(self):
        for _ in range(access.MAX_FAILURES):
            self.assertEqual(self.sign_in("boss", "wrong")[1].status_code, 401)
        self.assertEqual(self.sign_in("boss")[1].status_code, 429)
        self.assertEqual(self.sign_in("guest")[1].status_code, 200)               # other names are not locked
        self.assertEqual(self.sign_in("nobody", "x")[1].status_code, 401)

    def test_a_sign_in_body_that_isnt_a_form_is_refused_not_an_error(self):
        client = app.test_client()
        for body in (["x"], "hello", 123, None):
            self.assertEqual(client.post("/api/login", json=body).status_code, 401, body)

    def test_a_missing_name_costs_one_password_check_like_a_real_one(self):
        from unittest import mock
        access._dummy_hash = None
        with mock.patch.object(access, "generate_password_hash", wraps=access.generate_password_hash) as made, \
             mock.patch.object(access, "check_password_hash", wraps=access.check_password_hash) as checked:
            for name in ("nobody", "noone", "boss"):
                app.test_client().post("/api/login", json={"name": name, "password": "wrong password"})
        self.assertLessEqual(made.call_count, 1)                  # the dummy hash, made once
        self.assertEqual(checked.call_count, 3)                   # one check per attempt, whatever the name

    def test_one_address_trying_many_names_is_stopped(self):
        client = app.test_client()
        codes = [client.post("/api/login", json={"name": f"n{i}", "password": "wrong password"}).status_code
                 for i in range(access.MAX_ADDRESS_FAILURES + 1)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(codes[:-1], [401] * access.MAX_ADDRESS_FAILURES)

    def test_attempts_sent_all_at_once_are_all_counted(self):
        from concurrent.futures import ThreadPoolExecutor
        def guess(i):
            return app.test_client().post("/api/login", json={"name": f"n{i}", "password": "wrong password"},
                                          environ_base={"REMOTE_ADDR": "198.51.100.3"}).status_code
        from unittest import mock
        import threading
        with mock.patch.object(access, "_in_line", threading.BoundedSemaphore(64)), ThreadPoolExecutor(16) as pool:
            codes = list(pool.map(guess, range(40)))                  # all 16 wait for a turn together
        self.assertEqual(codes.count(401), access.MAX_ADDRESS_FAILURES)
        self.assertEqual(codes.count(429), 40 - access.MAX_ADDRESS_FAILURES)

    def test_sign_ins_never_hold_more_than_four_threads(self):
        held = [access._in_line.acquire(blocking=False) for _ in range(4)]
        try:
            answer = app.test_client().post("/api/login", json={"name": "boss", "password": PASSWORD})
        finally:
            for _ in held:
                access._in_line.release()
        self.assertEqual(answer.status_code, 503)

    def test_a_right_password_doesnt_use_up_the_address_allowance(self):
        for _ in range(access.MAX_ADDRESS_FAILURES + 2):
            self.assertEqual(app.test_client().post("/api/login", json={"name": "boss", "password": PASSWORD}).status_code, 200)

    def test_a_token_with_accents_is_refused_not_an_error(self):
        client = app.test_client()
        self.assertEqual(client.get("/api/session", headers={"X-TVV-App": "\u00e9"}).status_code, 200)
        self.assertEqual(client.get("/api/channels", headers={"X-TVV-App": "\u00e9"}).status_code, 401)
        self.assertEqual(client.get("/?app=%C3%A9").status_code, 302)

    def test_a_password_that_isnt_proper_text_is_refused_not_an_error(self):
        client = app.test_client()
        half = b'{"name": "boss", "password": "\\ud800 and more"}'          # a lone half of a character
        self.assertEqual(client.post("/api/login", data=half, content_type="application/json").status_code, 401)
        for password in ("\ud800 and more text", 12345678901, ["a"] * 12):
            self.assertTrue(access.save_user("someone", password), repr(password))

    def test_too_many_password_checks_at_once_are_turned_away(self):
        saved = access.HASH_WAIT
        access.HASH_WAIT = 0.1
        taken = [access._hashing.acquire(), access._hashing.acquire()]
        try:
            answer = app.test_client().post("/api/login", json={"name": "boss", "password": PASSWORD})
        finally:
            for _ in taken:
                access._hashing.release()
            access.HASH_WAIT = saved
        self.assertEqual(answer.status_code, 503)

    def test_through_the_tunnel_only_https(self):
        tunnel = {"Host": "console.example", "CF-Connecting-IP": "203.0.113.9"}
        plain = app.test_client().post("/api/login?x=1", headers=dict(tunnel, **{"CF-Visitor": '{"scheme":"http"}'}),
                                       json={"name": "boss", "password": PASSWORD})
        self.assertEqual(plain.status_code, 308)
        self.assertEqual(plain.headers["Location"], "https://console.example/api/login?x=1")
        secure = app.test_client().get("/api/session", headers=dict(tunnel, **{"CF-Visitor": '{"scheme":"https"}'}))
        self.assertIn("max-age=", secure.headers.get("Strict-Transport-Security", ""))
        self.assertEqual(secure.headers.get("Cache-Control"), "no-store")

    def test_the_console_cant_be_put_in_another_sites_frame(self):
        web_sign_in(False)
        answer = app.test_client().get("/api/settings")
        self.assertEqual(answer.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", answer.headers.get("Content-Security-Policy", ""))

    def test_the_window_opens_with_a_one_time_ticket(self):
        client = app.test_client()
        ticket = access.new_window_ticket()
        self.assertNotIn(self.token, access.WINDOW_TICKET_PATH.read_text(encoding="utf-8"))
        self.assertEqual(client.get(f"/?app={ticket}").status_code, 302)
        self.assertEqual(client.get("/api/settings").status_code, 200)            # the cookie it got is the app's
        again = app.test_client()
        again.get(f"/?app={ticket}")                                               # spent
        self.assertEqual(again.get("/api/settings").status_code, 401)
        stale = access.new_window_ticket()
        made = access.WINDOW_TICKET_PATH.read_text(encoding="utf-8").split()[1]
        access.WINDOW_TICKET_PATH.write_text(f"{stale} {int(made) - access.TICKET_SECONDS - 1}", encoding="utf-8")
        late = app.test_client()
        late.get(f"/?app={stale}")
        self.assertEqual(late.get("/api/settings").status_code, 401)
        printed = app.test_client()                                                # the address a terminal shows
        printed.get(f"/?app={self.token}")
        self.assertEqual(printed.get("/api/settings").status_code, 200)

    def test_a_stranger_cant_send_a_huge_request(self):
        client = app.test_client()
        big = client.post("/api/login", data=b'{"name": "' + b"x" * 200_000 + b'"}', content_type="application/json")
        self.assertEqual(big.status_code, 413)
        self.assertEqual(client.post("/api/login", json={"name": "boss", "password": PASSWORD}).status_code, 200)

    def test_wrong_passwords_for_many_names_dont_pile_up(self):
        for i in range(1200):
            access._failures[("198.51.100.1", f"gone{i}")] = (1, 0)       # long expired
        client = app.test_client()
        client.post("/api/login", json={"name": "x" * 5000, "password": "wrong password"})
        self.assertLess(len(access._failures), 10)
        self.assertTrue(all(name is None or len(name) <= 40 for _, name in access._failures))

    def test_only_the_tunnel_may_name_the_callers_address(self):
        # From another machine, a made-up CF-Connecting-IP must not reset the lock.
        client = app.test_client()
        for attempt in range(access.MAX_FAILURES + 1):
            response = client.post("/api/login", json={"name": "boss", "password": "wrong"},
                                   headers={"CF-Connecting-IP": f"203.0.113.{attempt}"},
                                   environ_base={"REMOTE_ADDR": "192.0.2.7"})
        self.assertEqual(response.status_code, 429)
        # Through the tunnel (from this machine) the header is the caller, so others aren't locked out.
        self.assertEqual(client.post("/api/login", json={"name": "boss", "password": PASSWORD},
                                     headers={"CF-Connecting-IP": "198.51.100.1"}).status_code, 200)

    def test_signing_out_ends_every_copy_of_the_cookie(self):
        client, _ = self.sign_in("guest")
        cookie = client.get_cookie("tvv_session").value
        self.assertEqual(client.post("/api/logout").status_code, 200)
        copy = app.test_client()
        copy.set_cookie("tvv_session", cookie)
        self.assertEqual(copy.get("/api/channels").status_code, 401)

    def test_changing_a_password_or_removing_an_account_signs_it_out(self):
        client, _ = self.sign_in("guest")
        access.save_user("guest", "another long password", channels=["one"])
        self.assertEqual(client.get("/api/channels").status_code, 401)
        client, _ = self.sign_in("guest", "another long password")
        access.delete_user("guest")
        self.assertEqual(client.get("/api/channels").status_code, 401)

    def test_an_account_changes_its_own_password(self):
        client, _ = self.sign_in("guest")
        elsewhere, _ = self.sign_in("guest")                                        # the same account in another browser
        change = lambda **body: client.post("/api/password", json=body)
        self.assertEqual(change(current="wrong", new="a brand new password").status_code, 400)
        self.assertEqual(change(current=PASSWORD, new="short").status_code, 400)
        self.assertEqual(change(current=PASSWORD, new=PASSWORD).status_code, 400)
        self.assertEqual(change(current=PASSWORD, new="a brand new password").status_code, 200)
        self.assertEqual(client.get("/api/channels").status_code, 200)             # this browser stays signed in
        self.assertEqual(elsewhere.get("/api/channels").status_code, 401)          # the other one does not
        self.assertEqual(self.sign_in("guest")[1].status_code, 401)                # the old password is finished
        self.assertEqual(self.sign_in("guest", "a brand new password")[1].status_code, 200)
        self.assertEqual(access.load_users()["guest"]["channels"], ["one"])        # nothing else about it changed
        app_window = app.test_client()                                             # the app itself has no account
        self.assertEqual(app_window.post("/api/password", json={}, headers={access.APP_HEADER: self.token}).status_code, 400)

    def test_what_an_account_may_do_is_ticked_one_by_one(self):
        client, _ = self.sign_in("guest")
        session = lambda: client.get("/api/session").get_json()
        self.assertEqual((session()["may_fillers"], session()["may_watermark"], session()["may_create"]), (False, False, False))
        access.save_user("guest", channels=["one"], may_fillers=True)
        self.assertEqual((session()["may_fillers"], session()["may_watermark"]), (True, False))
        access.save_user("guest", channels=["one"], may_watermark=True)
        self.assertEqual((session()["may_fillers"], session()["may_watermark"]), (False, True))
        boss, _ = self.sign_in("boss")                                             # an administrator may do all of it
        self.assertTrue(all(boss.get("/api/session").get_json()[p] for p in access.PERMISSIONS))

    def test_account_rules(self):
        self.assertIn("10 characters", access.save_user("new", "short"))
        self.assertIn("needs a password", access.save_user("new"))
        self.assertIn("name is", access.save_user("a b", PASSWORD))
        stored = Path(access.USERS_PATH).read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, stored)                                         # only a hash is kept
        boss, _ = self.sign_in("boss")
        self.assertEqual(boss.delete("/api/users/boss").status_code, 400)          # not the account in use
        self.assertNotIn("hash", json.dumps(boss.get("/api/users").get_json()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
