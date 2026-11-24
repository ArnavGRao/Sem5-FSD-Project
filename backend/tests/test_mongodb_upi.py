from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from bson import ObjectId
from bson.decimal128 import Decimal128
from pymongo.errors import PyMongoError, WriteError

from app.core.db import (
    ACCOUNTS_COLLECTION,
    AUDIT_LOGS_COLLECTION,
    HISTORY_VIEW,
    TRANSACTIONS_COLLECTION,
    USERS_COLLECTION,
    close_client,
    ensure_database_setup,
    get_client,
    get_database,
)
from app.core.service_errors import ServiceError
from app.models.requests import (
    AccountCreateRequest,
    HideTransactionsRequest,
    LoginRequest,
    TransferRequest,
    UnhideTransactionsRequest,
    UserRegistrationRequest,
    ViewHiddenTransactionsRequest,
)
from app.services.accounts import add_balance, create_account, get_account_details
from app.services.transactions import (
    get_hidden_transactions,
    get_transaction_history,
    hide_transactions,
    process_transfer,
    unhide_transactions,
)
from app.services.users import authenticate_user, delete_user, register_user

TEST_DB_NAME = "UPI_System_test"


class MongoDBUPISystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = get_client()
        cls.db = get_database(TEST_DB_NAME)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.drop_database(TEST_DB_NAME)
        close_client()

    def setUp(self) -> None:
        self.client.drop_database(TEST_DB_NAME)
        ensure_database_setup(self.db)

    def _create_user_with_account(
        self, phone: str, password: str, vpa: str, balance: str = "0.00"
    ) -> tuple[str, str]:
        user_id = register_user(
            UserRegistrationRequest(phone=phone, password=password),
            db=self.db,
        )
        account_id = create_account(
            AccountCreateRequest(
                user_id=user_id,
                vpa=vpa,
                initial_balance=Decimal(balance),
            ),
            db=self.db,
        )
        return user_id, account_id

    def test_fra1_and_nfrb2_uniqueness_and_bcrypt_hashing(self) -> None:
        user_id, account_id = self._create_user_with_account(
            "9876543210", "StrongPass123", "alice@upi", "500.00"
        )

        # NFRB.2: password stored strictly as bcrypt hash.
        user_doc = self.db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)})
        self.assertIsNotNone(user_doc)
        self.assertTrue(user_doc["password_hash"].startswith("$2"))
        self.assertNotEqual(user_doc["password_hash"], "StrongPass123")

        # FRA.1: duplicate mobile number rejected.
        with self.assertRaises(ServiceError) as dup_user_ctx:
            register_user(
                UserRegistrationRequest(phone="9876543210", password="AnotherPassword1"),
                db=self.db,
            )
        self.assertEqual(dup_user_ctx.exception.status_code, 409)

        # FRA.1: duplicate VPA rejected.
        with self.assertRaises(ServiceError) as dup_vpa_ctx:
            create_account(
                AccountCreateRequest(user_id=user_id, vpa="alice@upi", initial_balance=Decimal("0.00")),
                db=self.db,
            )
        self.assertEqual(dup_vpa_ctx.exception.status_code, 409)

        # Login succeeds by both mobile number and VPA.
        by_phone = authenticate_user(
            LoginRequest(identifier="9876543210", password="StrongPass123"),
            db=self.db,
        )
        by_vpa = authenticate_user(
            LoginRequest(identifier="alice@upi", password="StrongPass123"),
            db=self.db,
        )
        self.assertEqual(by_phone["user_id"], user_id)
        self.assertEqual(by_vpa["active_account_id"], account_id)

        with self.assertRaises(ServiceError) as bad_auth:
            authenticate_user(
                LoginRequest(identifier="alice@upi", password="WrongPassword1"),
                db=self.db,
            )
        self.assertEqual(bad_auth.exception.status_code, 401)

    def test_fra2_json_schema_balance_and_amount_assertions(self) -> None:
        _, account_id = self._create_user_with_account(
            "9876543211", "StrongPass123", "bob@upi", "10.00"
        )

        # MongoDB engine rejects negative balance via $jsonSchema validator.
        with self.assertRaises(WriteError) as neg_bal_ctx:
            self.db[ACCOUNTS_COLLECTION].update_one(
                {"_id": ObjectId(account_id)},
                {"$set": {"balance": Decimal128("-0.01")}},
            )
        self.assertEqual(neg_bal_ctx.exception.code, 121)

        # MongoDB engine rejects zero or negative transaction amount.
        with self.assertRaises(WriteError) as zero_amt_ctx:
            self.db[TRANSACTIONS_COLLECTION].insert_one(
                {
                    "sender_account_id": ObjectId(account_id),
                    "receiver_account_id": ObjectId(),
                    "amount": Decimal128("0.00"),
                    "status": "Pending",
                    "created_at": self.db[ACCOUNTS_COLLECTION].find_one({"_id": ObjectId(account_id)})["created_at"],
                    "updated_at": self.db[ACCOUNTS_COLLECTION].find_one({"_id": ObjectId(account_id)})["created_at"],
                }
            )
        self.assertEqual(zero_amt_ctx.exception.code, 121)

    def test_fra3_referential_integrity(self) -> None:
        # Cannot create account for non-existent user.
        with self.assertRaises(ServiceError) as missing_user_ctx:
            create_account(
                AccountCreateRequest(
                    user_id=str(ObjectId()),
                    vpa="orphan@upi",
                    initial_balance=Decimal("0.00"),
                ),
                db=self.db,
            )
        self.assertEqual(missing_user_ctx.exception.status_code, 404)

        user_id, account_id = self._create_user_with_account(
            "9876543212", "StrongPass123", "carol@upi", "0.00"
        )

        # ON DELETE RESTRICT equivalent blocks deleting user with active accounts.
        with self.assertRaises(ServiceError) as restrict_ctx:
            delete_user(user_id, db=self.db)
        self.assertEqual(restrict_ctx.exception.status_code, 409)

        self.db[ACCOUNTS_COLLECTION].delete_one({"_id": ObjectId(account_id)})
        delete_user(user_id, db=self.db)
        self.assertIsNone(self.db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)}))

    def test_frb1_transfer_success_failure_and_compensating_rollback(self) -> None:
        _, alice_acc = self._create_user_with_account("9111111111", "StrongPass123", "alice@upi", "1000.00")
        _, bob_acc = self._create_user_with_account("9222222222", "StrongPass123", "bob@upi", "0.00")

        # Add balance works atomically.
        added = add_balance(bob_acc, Decimal("50.25"), db=self.db)
        self.assertEqual(added["new_balance"], "50.25")

        # Successful transfer preserves exact decimal precision.
        tx_id = process_transfer(
            TransferRequest(sender_vpa="alice@upi", receiver_vpa="bob@upi", amount=Decimal("123.45")),
            db=self.db,
        )
        self.assertEqual(get_account_details(alice_acc, db=self.db)["balance"], "876.55")
        self.assertEqual(get_account_details(bob_acc, db=self.db)["balance"], "173.70")

        # Pending markers cleaned up after completion.
        self.assertEqual(
            self.db[ACCOUNTS_COLLECTION].find_one({"_id": ObjectId(alice_acc)})["pending_transactions"],
            [],
        )
        self.assertEqual(
            self.db[TRANSACTIONS_COLLECTION].find_one({"_id": ObjectId(tx_id)})["status"],
            "Completed",
        )

        # Insufficient balance records Failed transaction and leaves balances untouched.
        with self.assertRaises(ServiceError) as insuff_ctx:
            process_transfer(
                TransferRequest(sender_vpa="alice@upi", receiver_vpa="bob@upi", amount=Decimal("5000.00")),
                db=self.db,
            )
        self.assertEqual(insuff_ctx.exception.status_code, 400)
        self.assertEqual(get_account_details(alice_acc, db=self.db)["balance"], "876.55")
        self.assertEqual(get_account_details(bob_acc, db=self.db)["balance"], "173.70")

        # Simulated DB error on receiver credit triggers compensating rollback to sender.
        real_get_collection = __import__("app.services.transactions", fromlist=["get_collection"]).get_collection
        original_accounts_coll = real_get_collection(ACCOUNTS_COLLECTION, self.db)
        original_find_one_and_update = original_accounts_coll.find_one_and_update
        call_count = {"n": 0}

        def failing_second_update(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise PyMongoError("Simulated crash during receiver credit")
            return original_find_one_and_update(*args, **kwargs)

        with patch.object(original_accounts_coll, "find_one_and_update", side_effect=failing_second_update), patch(
            "app.services.transactions.get_collection",
            side_effect=lambda name, db=None, **kw: (
                original_accounts_coll if name == ACCOUNTS_COLLECTION else real_get_collection(name, db, **kw)
            ),
        ):
            with self.assertRaises(ServiceError) as rollback_ctx:
                process_transfer(
                    TransferRequest(sender_vpa="alice@upi", receiver_vpa="bob@upi", amount=Decimal("100.00")),
                    db=self.db,
                )
            self.assertEqual(rollback_ctx.exception.status_code, 500)

        # Sender balance fully restored and pending list cleared.
        self.assertEqual(get_account_details(alice_acc, db=self.db)["balance"], "876.55")
        self.assertEqual(get_account_details(bob_acc, db=self.db)["balance"], "173.70")
        self.assertEqual(
            self.db[ACCOUNTS_COLLECTION].find_one({"_id": ObjectId(alice_acc)})["pending_transactions"],
            [],
        )

    def test_frb2_concurrency_prevents_double_spend_and_lost_updates(self) -> None:
        # 1. Double-spend test: 6 concurrent Rs 100 transfers from Rs 200 account -> exactly 2 succeed.
        _, sender_acc = self._create_user_with_account("9333333331", "StrongPass123", "sender@upi", "200.00")
        _, receiver_acc = self._create_user_with_account("9333333332", "StrongPass123", "receiver@upi", "0.00")

        def attempt_debit(_idx: int) -> bool:
            try:
                process_transfer(
                    TransferRequest(sender_vpa="sender@upi", receiver_vpa="receiver@upi", amount=Decimal("100.00")),
                    db=self.db,
                )
                return True
            except ServiceError:
                return False

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(attempt_debit, range(6)))

        self.assertEqual(sum(results), 2)
        self.assertEqual(get_account_details(sender_acc, db=self.db)["balance"], "0.00")
        self.assertEqual(get_account_details(receiver_acc, db=self.db)["balance"], "200.00")

        # 2. Lost-update test: 5 distinct senders concurrently send Rs 50 to the same receiver.
        sender_vpas = []
        for idx in range(5):
            vpa = f"fanin{idx}@upi"
            self._create_user_with_account(f"944444444{idx}", "StrongPass123", vpa, "50.00")
            sender_vpas.append(vpa)

        def send_to_shared(vpa: str) -> str:
            return process_transfer(
                TransferRequest(sender_vpa=vpa, receiver_vpa="receiver@upi", amount=Decimal("50.00")),
                db=self.db,
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            tx_ids = list(pool.map(send_to_shared, sender_vpas))

        self.assertEqual(len(tx_ids), 5)
        self.assertEqual(get_account_details(receiver_acc, db=self.db)["balance"], "450.00")

    def test_frc1_and_frc2_audit_logs_and_last_active_updates(self) -> None:
        user_id = register_user(
            UserRegistrationRequest(phone="9555555551", password="StrongPass123"),
            db=self.db,
        )
        t0 = self.db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)})["last_active"]
        time.sleep(0.02)

        create_account(
            AccountCreateRequest(user_id=user_id, vpa="auditsender@upi", initial_balance=Decimal("100.00")),
            db=self.db,
        )
        t1 = self.db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)})["last_active"]
        self.assertGreater(t1, t0)

        self._create_user_with_account("9555555552", "StrongPass123", "auditrecv@upi", "0.00")
        time.sleep(0.02)

        tx_id = process_transfer(
            TransferRequest(sender_vpa="auditsender@upi", receiver_vpa="auditrecv@upi", amount=Decimal("40.00")),
            db=self.db,
        )
        t2 = self.db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)})["last_active"]
        self.assertGreater(t2, t1)

        logs = list(
            self.db[AUDIT_LOGS_COLLECTION]
            .find({"transaction_id": ObjectId(tx_id)})
            .sort("logged_at", 1)
        )
        self.assertEqual(len(logs), 2)
        self.assertEqual((logs[0]["action_type"], logs[0]["old_status"], logs[0]["new_status"]), ("Created", None, "Pending"))
        self.assertEqual((logs[1]["action_type"], logs[1]["old_status"], logs[1]["new_status"]), ("Updated", "Pending", "Completed"))

    def test_frd2_nfra1_nfra2_view_history_and_index_plan(self) -> None:
        _, alice_acc = self._create_user_with_account("9666666661", "StrongPass123", "viewa@upi", "500.00")
        self._create_user_with_account("9666666662", "StrongPass123", "viewb@upi", "100.00")

        tx1 = process_transfer(
            TransferRequest(sender_vpa="viewa@upi", receiver_vpa="viewb@upi", amount=Decimal("25.00")),
            db=self.db,
        )
        time.sleep(0.01)
        tx2 = process_transfer(
            TransferRequest(sender_vpa="viewb@upi", receiver_vpa="viewa@upi", amount=Decimal("10.00")),
            db=self.db,
        )

        alice_history = get_transaction_history("viewa@upi", db=self.db)
        self.assertEqual([item["transaction_id"] for item in alice_history], [tx2, tx1])
        self.assertEqual([item["type"] for item in alice_history], ["CREDIT", "DEBIT"])
        self.assertEqual(alice_history[0]["sender_vpa"], "viewb@upi")
        self.assertEqual(alice_history[0]["receiver_vpa"], "viewa@upi")

        # Verify MongoDB uses indexes (IXSCAN) when querying the view by account IDs.
        explain = self.db.command(
            "explain",
            {
                "find": HISTORY_VIEW,
                "filter": {
                    "$or": [
                        {"sender_account_id": ObjectId(alice_acc)},
                        {"receiver_account_id": ObjectId(alice_acc)},
                    ]
                },
                "sort": {"created_at": -1},
            },
            verbosity="queryPlanner",
        )
        self.assertIn("IXSCAN", str(explain))

    def test_frd3_and_frd4_password_protected_privacy(self) -> None:
        self._create_user_with_account("9777777771", "AliceSecret1", "priva@upi", "300.00")
        self._create_user_with_account("9777777772", "BobSecret123", "privb@upi", "300.00")
        self._create_user_with_account("9777777773", "CarolSecret1", "privc@upi", "300.00")

        tx_ab = process_transfer(
            TransferRequest(sender_vpa="priva@upi", receiver_vpa="privb@upi", amount=Decimal("50.00")),
            db=self.db,
        )
        tx_bc = process_transfer(
            TransferRequest(sender_vpa="privb@upi", receiver_vpa="privc@upi", amount=Decimal("20.00")),
            db=self.db,
        )

        # Wrong password rejected for hide and view hidden.
        with self.assertRaises(ServiceError) as bad_hide:
            hide_transactions(
                HideTransactionsRequest(vpa="priva@upi", password="WrongPassword", transaction_ids=[tx_ab]),
                db=self.db,
            )
        self.assertEqual(bad_hide.exception.status_code, 401)

        with self.assertRaises(ServiceError) as bad_view:
            get_hidden_transactions(
                ViewHiddenTransactionsRequest(vpa="priva@upi", password="WrongPassword"),
                db=self.db,
            )
        self.assertEqual(bad_view.exception.status_code, 401)

        # Cannot hide a transaction that does not belong to this VPA.
        with self.assertRaises(ServiceError) as foreign_hide:
            hide_transactions(
                HideTransactionsRequest(vpa="priva@upi", password="AliceSecret1", transaction_ids=[tx_bc]),
                db=self.db,
            )
        self.assertEqual(foreign_hide.exception.status_code, 404)

        # Valid password hides transaction from default history and reveals it in hidden endpoint.
        hide_result = hide_transactions(
            HideTransactionsRequest(vpa="priva@upi", password="AliceSecret1", transaction_ids=[tx_ab]),
            db=self.db,
        )
        self.assertEqual(hide_result["hidden_count"], 1)
        self.assertEqual(get_transaction_history("priva@upi", db=self.db), [])

        hidden = get_hidden_transactions(
            ViewHiddenTransactionsRequest(vpa="priva@upi", password="AliceSecret1"),
            db=self.db,
        )
        self.assertEqual([item["transaction_id"] for item in hidden], [tx_ab])

        # Receiver (privb@upi) still sees the transaction normally.
        bob_visible_ids = [item["transaction_id"] for item in get_transaction_history("privb@upi", db=self.db)]
        self.assertIn(tx_ab, bob_visible_ids)

        # Unhide requires valid password and restores transaction to default history.
        with self.assertRaises(ServiceError) as bad_unhide:
            unhide_transactions(
                UnhideTransactionsRequest(vpa="priva@upi", password="WrongPassword", transaction_ids=[tx_ab]),
                db=self.db,
            )
        self.assertEqual(bad_unhide.exception.status_code, 401)

        unhide_transactions(
            UnhideTransactionsRequest(vpa="priva@upi", password="AliceSecret1", transaction_ids=[tx_ab]),
            db=self.db,
        )
        self.assertEqual(
            [item["transaction_id"] for item in get_transaction_history("priva@upi", db=self.db)],
            [tx_ab],
        )
        self.assertEqual(
            get_hidden_transactions(
                ViewHiddenTransactionsRequest(vpa="priva@upi", password="AliceSecret1"),
                db=self.db,
            ),
            [],
        )


class MongoDBHTTPIntegrationTests(unittest.TestCase):
    HTTP_DB_NAME = "UPI_System_http_test"

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = get_client()
        cls.client.drop_database(cls.HTTP_DB_NAME)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]

        cls.base_url = f"http://127.0.0.1:{cls.port}"
        backend_dir = str(Path(__file__).resolve().parents[1])
        env = os.environ.copy()
        env["MONGO_DB_NAME"] = cls.HTTP_DB_NAME
        env["PYTHONPATH"] = backend_dir

        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
                "--log-level",
                "warning",
            ],
            cwd=backend_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                status, _ = cls._request("GET", "/health")
                if status == 200:
                    return
            except Exception:
                time.sleep(0.1)

        cls.tearDownClass()
        raise RuntimeError("FastAPI test server failed to start within 10 seconds.")

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "proc", None) is not None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        cls.client.drop_database(cls.HTTP_DB_NAME)

    @classmethod
    def _request(
        cls, method: str, path: str, body: dict | None = None
    ) -> tuple[int, dict | list | None]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib_request.Request(f"{cls.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib_request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else None
        except urllib_error.HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw) if raw else None

    def test_full_http_lifecycle(self) -> None:
        status, health = self._request("GET", "/health/db")
        self.assertEqual(status, 200)
        self.assertEqual(health, {"status": "ok", "database": "connected"})

        status, u1 = self._request(
            "POST", "/api/users/register", {"phone": "9000000001", "password": "Password123"}
        )
        self.assertEqual(status, 201)
        status, u2 = self._request(
            "POST", "/api/users/register", {"phone": "9000000002", "password": "Password123"}
        )
        self.assertEqual(status, 201)

        status, a1 = self._request(
            "POST",
            "/api/accounts/create",
            {"user_id": u1["user_id"], "vpa": "httpa@upi", "initial_balance": "0.00"},
        )
        self.assertEqual(status, 201)
        status, a2 = self._request(
            "POST",
            "/api/accounts/create",
            {"user_id": u2["user_id"], "vpa": "httpb@upi", "initial_balance": "0.00"},
        )
        self.assertEqual(status, 201)

        status, added = self._request(
            "POST",
            f"/api/accounts/{a1['account_id']}/add-balance",
            {"account_id": a1["account_id"], "amount": 250},
        )
        self.assertEqual(status, 200)
        self.assertEqual(added["new_balance"], "250.00")

        status, login = self._request(
            "POST", "/api/auth/login", {"identifier": "httpa@upi", "password": "Password123"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(login["accounts"][0]["balance"], "250.00")

        status, transfer = self._request(
            "POST",
            "/api/transactions/transfer",
            {"sender_vpa": "httpa@upi", "receiver_vpa": "httpb@upi", "amount": 75.5},
        )
        self.assertEqual(status, 200)
        tx_id = transfer["transaction_id"]

        status, acct1 = self._request("GET", f"/api/accounts/{a1['account_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(acct1["balance"], "174.50")

        query = urllib_parse.urlencode({"vpa": "httpa@upi"})
        status, history = self._request("GET", f"/api/transactions/history/?{query}")
        self.assertEqual(status, 200)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["transaction_id"], tx_id)
        self.assertEqual(history[0]["type"], "DEBIT")

        # Hide rejected on wrong password, allowed on valid password.
        status, _ = self._request(
            "POST",
            "/api/transactions/hide",
            {"vpa": "httpa@upi", "password": "WrongPassword", "transaction_ids": [tx_id]},
        )
        self.assertEqual(status, 401)

        status, _ = self._request(
            "POST",
            "/api/transactions/hide",
            {"vpa": "httpa@upi", "password": "Password123", "transaction_ids": [tx_id]},
        )
        self.assertEqual(status, 200)

        status, history_after_hide = self._request("GET", f"/api/transactions/history/?{query}")
        self.assertEqual(status, 200)
        self.assertEqual(history_after_hide, [])

        status, hidden_rows = self._request(
            "POST",
            "/api/transactions/hidden",
            {"vpa": "httpa@upi", "password": "Password123"},
        )
        self.assertEqual(status, 200)
        self.assertEqual([row["transaction_id"] for row in hidden_rows], [tx_id])

        status, _ = self._request(
            "POST",
            "/api/transactions/unhide",
            {"vpa": "httpa@upi", "password": "Password123", "transaction_ids": [tx_id]},
        )
        self.assertEqual(status, 200)

        status, history_after_unhide = self._request("GET", f"/api/transactions/history/?{query}")
        self.assertEqual(status, 200)
        self.assertEqual([row["transaction_id"] for row in history_after_unhide], [tx_id])


if __name__ == "__main__":
    unittest.main()
