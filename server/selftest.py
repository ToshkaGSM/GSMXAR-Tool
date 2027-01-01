"""Verify the staged Guard files with a fake chat and an in-memory database."""
import os
from pathlib import Path
import re
import sys


def main():
    keyfile = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("offline.key")
    os.environ.update(MTKGUARD_DB=":memory:", MTKGUARD_FAKE_TG="1",
                      MTKGUARD_BOT_TOKEN="", MTKGUARD_CHAT_ID="-1001",
                      MTKGUARD_ADMINS="guardtest", MTKGUARD_OFFLINE_ADMIN_IDS="99",
                      MTKGUARD_OFFLINE_KEY=str(keyfile))
    import mtkguard_server as guard
    from guard_protocol import Challenge

    c = Challenge("SELF-TEST", "temporary-test-device")
    chat = {"id": -1001, "type": "supergroup"}
    guard.handle_message({"chat": chat, "text": "/offline " + c.request.blob})
    card = guard.FAKE_SENT[-1][1]
    if "reply_markup" not in card:
        sys.exit("Guard self-test failed. Check offline.key and guard_public.py.")
    data = card["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    guard.handle_callback({"data": data, "id": "test", "from": {"id": 99},
                           "message": {"chat": chat, "message_id": 1}})
    edits = [m["text"] for k, m in guard.FAKE_SENT if k == "editMessageText"]
    if len(edits) != 1:
        sys.exit("No offline response.")
    response = re.findall("<code>(.*?)</code>", edits[0])[-1]
    if not c.consume(response) or c.consume(response):
        sys.exit("Invalid or reusable response.")
    print("Guard offline self-test passed. No Telegram requests.")


if __name__ == "__main__":
    main()
