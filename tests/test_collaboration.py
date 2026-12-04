import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adp_sdk import ADPClient


def response(data):
    reply = BytesIO(json.dumps({"code": "success", "data": data}).encode("utf-8"))
    reply.status = 200
    return reply


class CollaborationTests(unittest.TestCase):
    def test_gets_and_submits_a_collaboration_task(self):
        opener = Mock()
        opener.open.side_effect = [response({"task_state": 2}), response({"file_status": 4})]
        client = ADPClient(api_key="fixture-key", tenant="test-tenant", opener=opener)

        task = client.collaboration.get_task("review-1")
        self.assertEqual(task["data"]["task_state"], 2)
        payload = {
            "file_task_id": "review-1",
            "collaboration_result": [{
                "field_name": "invoice_number", "field_type": "string", "field_values": ["INV-002"],
            }],
        }
        result = client.collaboration.submit_result(**payload)
        self.assertEqual(result["data"]["file_status"], 4)

        get_request, submit_request = [call.args[0] for call in opener.open.call_args_list]
        prefix = "https://adp.laiye.com/open/agentic_doc_processor/test-tenant/v1"
        self.assertEqual(get_request.full_url, prefix + "/collaboration/task/review-1")
        self.assertEqual(get_request.get_method(), "GET")
        self.assertIsNone(get_request.data)
        self.assertEqual(submit_request.full_url, prefix + "/collaboration/result/update")
        self.assertEqual(submit_request.get_method(), "POST")
        self.assertEqual(json.loads(submit_request.data), payload)
