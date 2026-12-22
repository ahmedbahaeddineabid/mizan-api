"""A local stand-in for the Claude Messages API, used by app_tests.py. Never contacts Anthropic.

  python tests/mock_api.py <port>

Answers POST /v1/messages: JSON for non-streaming calls (query rewrite, intake questions,
follow-up checks), server-sent events for the streamed advice. Settings (environment):
  MOCK_STATUS=401          every call fails with that HTTP status
  MOCK_UNCLEAR_ROUNDS=n    follow-up checks keep asking questions up to round n (default 1: none)
  MOCK_LOG=<file>          append each request (path, beta header, body) as one JSON line
"""
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATUS = int(os.environ.get("MOCK_STATUS", "200"))
UNCLEAR = int(os.environ.get("MOCK_UNCLEAR_ROUNDS", "1"))
LOG = os.environ.get("MOCK_LOG")
USAGE = {"input_tokens": 100, "output_tokens": 5, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
# the streamed advice: a consultation paper (REPORT_SCHEMA), the same sample for every case
SAMPLE_REPORT = {k: v for k, v in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                              "sample_report.json"), encoding="utf-8")).items()
                 if not k.startswith("_")}

FIRST_QUESTIONS = [
    {"question": "هل كنت تعلم بالأمر وقت التعاقد؟", "why": "(سبب تجريبي) العلم وقت التعاقد يغيّر الحكم.",
     "options": ["نعم", "لا"]},
    {"question": "متى بدأت المشكلة؟", "why": "(سبب تجريبي) لبعض الدعاوى مدد.", "options": []},
    {"question": "هل لديك عقد أو مستندات؟", "why": "(سبب تجريبي) الإثبات.", "options": ["نعم", "لا"]},
    {"question": "كم المبلغ تقريباً؟", "why": "(سبب تجريبي) قيمة الدعوى.", "options": []},
    {"question": "ماذا تريد تحديداً؟", "why": "(سبب تجريبي) الطلب.", "options": []},
]


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def structured_reply(body):
    reply = {"queries": ["المطالبة بالحق", "فسخ العقد للإخلال"], "area": "civil", "city": "جدة"}
    if "needs_details" not in json.dumps(body.get("output_config", {})):
        return reply  # the query rewrite
    msgs = json.dumps(body["messages"], ensure_ascii=False)
    m = re.search(r"جولة متابعة رقم (\d+)", msgs)
    rnd = int(m.group(1)) if m else 1
    if rnd == 1:
        ask = "نص المادة" not in msgs
        return reply | {"needs_details": ask, "questions": FIRST_QUESTIONS if ask else []}
    ask = rnd <= UNCLEAR
    return reply | {"needs_details": ask, "questions": [
        {"question": f"(جولة {rnd}) هل أبلغت الطرف الآخر كتابياً؟", "why": "(سبب تجريبي)", "options": ["نعم", "لا"]},
        {"question": f"(جولة {rnd}) هل في العقد شرط يخص ذلك؟", "why": "(سبب تجريبي)",
         "options": ["نعم", "لا", "لا أعرف"]},
    ] if ask else []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if LOG:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"path": self.path, "beta": self.headers.get("anthropic-beta"), "body": body},
                                   ensure_ascii=False) + "\n")
        if STATUS != 200:
            return self.send_json(STATUS, {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}})
        if not body.get("stream"):
            text = json.dumps(structured_reply(body), ensure_ascii=False)
            return self.send_json(200, {"id": "msg_q", "type": "message", "role": "assistant", "model": body["model"],
                                        "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                                        "stop_sequence": None, "usage": USAGE})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        w = self.wfile.write
        w(sse("message_start", {"type": "message_start", "message": {
            "id": "msg_s", "type": "message", "role": "assistant", "model": body["model"], "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": USAGE}}))
        w(sse("content_block_start", {"type": "content_block_start", "index": 0,
                                      "content_block": {"type": "thinking", "thinking": "", "signature": ""}}))
        w(sse("content_block_delta", {"type": "content_block_delta", "index": 0,
                                      "delta": {"type": "signature_delta", "signature": "sig"}}))
        w(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
        w(sse("content_block_start", {"type": "content_block_start", "index": 1,
                                      "content_block": {"type": "text", "text": ""}}))
        report = json.dumps(SAMPLE_REPORT, ensure_ascii=False)
        size = max(1, len(report) // 8)
        for chunk in [report[i:i + size] for i in range(0, len(report), size)]:
            w(sse("content_block_delta", {"type": "content_block_delta", "index": 1,
                                          "delta": {"type": "text_delta", "text": chunk}}))
        w(sse("content_block_stop", {"type": "content_block_stop", "index": 1}))
        w(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                "usage": {"output_tokens": 40}}))
        w(sse("message_stop", {"type": "message_stop"}))


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
