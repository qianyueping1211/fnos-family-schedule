import os
import sys
import unittest

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app", "server"))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from updater import (  # noqa: E402
    AppCenterClient,
    AppCenterError,
    ERR_CODE_10900,
    is_newer_version,
    resolve_proxy,
    tag_to_manifest_version,
)


class TestUpdaterAppCenterRules(unittest.TestCase):
    def test_proxy_resolution(self):
        self.assertEqual(resolve_proxy("127.0.0.1:7890", probe_local=False), "http://127.0.0.1:7890")
        self.assertEqual(resolve_proxy("socks5h://127.0.0.1:7890", probe_local=False), "socks5h://127.0.0.1:7890")
        self.assertEqual(resolve_proxy("", probe_local=False), "")

    def test_version_parsing(self):
        self.assertEqual(tag_to_manifest_version("v0.1.0-custom.8"), "0.1.8")
        self.assertEqual(tag_to_manifest_version("v1.2.3-custom.45"), "1.2.3045")
        self.assertTrue(is_newer_version("0.1.8", "0.1.7"))
        self.assertFalse(is_newer_version("0.1.7", "0.1.7"))

    def test_verified_does_not_attach_signature_confirmation(self):
        captured = {}

        def fake_rpc(path, payload):
            if path == "/rpc/v1/update/info":
                return {"code": 0, "data": {"packageVerification": {"status": "verified", "fingerprint": "fp-1"}}}
            if path == "/rpc/v1/update/task":
                captured["submit"] = payload
                return {"code": 0, "data": {"taskId": "t-1"}}
            return {"code": 0}

        client = AppCenterClient(rpc_caller=fake_rpc)
        tid = client.submit_update_with_retry({"appName": "family-schedule"})
        self.assertEqual(tid, "t-1")
        self.assertNotIn("signatureConfirmation", captured["submit"]["systemParameters"])

    def test_non_verified_attaches_fresh_fingerprint(self):
        for status in ("unsigned", "invalid", "unavailable"):
            captured = {}

            def fake_rpc(path, payload, st=status):
                if path == "/rpc/v1/update/info":
                    return {"code": 0, "data": {"packageVerification": {"status": st, "fingerprint": f"fp-{st}"}}}
                if path == "/rpc/v1/update/task":
                    captured["submit"] = payload
                    return {"code": 0, "data": {"taskId": "t-2"}}
                return {"code": 0}

            client = AppCenterClient(rpc_caller=fake_rpc)
            client.submit_update_with_retry({"appName": "family-schedule"})
            self.assertEqual(captured["submit"]["systemParameters"]["signatureConfirmation"], f"fp-{status}")

    def test_missing_fingerprint_refuses_submit(self):
        called_submit = False

        def fake_rpc(path, payload):
            nonlocal called_submit
            if path == "/rpc/v1/update/info":
                return {"code": 0, "data": {"packageVerification": {"status": "unsigned"}}}
            if path == "/rpc/v1/update/task":
                called_submit = True
            return {"code": 0}

        client = AppCenterClient(rpc_caller=fake_rpc)
        with self.assertRaises(AppCenterError):
            client.submit_update_with_retry({"appName": "family-schedule"})
        self.assertFalse(called_submit)

    def test_submit_10900_retries_with_fresh_info_and_succeeds(self):
        info_calls = 0
        submit_calls = 0
        seen_fps = []

        def fake_rpc(path, payload):
            nonlocal info_calls, submit_calls
            if path == "/rpc/v1/update/info":
                info_calls += 1
                return {"code": 0, "data": {"packageVerification": {"status": "unsigned", "fingerprint": f"fp-{info_calls}"}}}
            if path == "/rpc/v1/update/task":
                submit_calls += 1
                seen_fps.append(payload["systemParameters"]["signatureConfirmation"])
                if submit_calls < 3:
                    return {"code": ERR_CODE_10900}
                return {"code": 0, "data": {"taskId": "t-ok"}}
            return {"code": 0}

        client = AppCenterClient(rpc_caller=fake_rpc)
        tid = client.submit_update_with_retry({"appName": "family-schedule"})
        self.assertEqual(tid, "t-ok")
        self.assertEqual(seen_fps, ["fp-1", "fp-2", "fp-3"])

    def test_poll_10900_resubmits_once_and_persistent_10900_gives_chinese_message(self):
        submits = 0
        polls = 0

        def fake_rpc(path, payload):
            nonlocal submits, polls
            if path == "/rpc/v1/update/info":
                return {"code": 0, "data": {"packageVerification": {"status": "unsigned", "fingerprint": f"fp-{submits+1}"}}}
            if path == "/rpc/v1/update/task":
                submits += 1
                return {"code": 0, "data": {"taskId": f"t-{submits}"}}
            if path == "/rpc/v1/common/status":
                polls += 1
                return {"code": ERR_CODE_10900}
            return {"code": 0}

        client = AppCenterClient(rpc_caller=fake_rpc)
        with self.assertRaises(AppCenterError) as ctx:
            client.submit_and_poll({"appName": "family-schedule"}, max_polls=5, poll_interval=0)
        self.assertEqual(ctx.exception.code, ERR_CODE_10900)
        self.assertIn("安装包校验已过期", str(ctx.exception))
        # Initial submit + 1 poll-10900 resubmit = 2 submits total
        self.assertEqual(submits, 2)


if __name__ == "__main__":
    unittest.main()
