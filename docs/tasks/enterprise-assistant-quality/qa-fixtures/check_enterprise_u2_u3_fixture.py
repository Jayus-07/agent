"""企业助手 U2/U3 合成证据的静态检查；不访问 API、数据库或模型。"""
import codecs
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def read_utf8(path):
    data = path.read_bytes()
    if data.startswith(codecs.BOM_UTF8):
        raise ValueError(f"文件含不必要的 UTF-8 BOM: {path.name}")
    return data.decode("utf-8")


class EnterpriseFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vectors = json.loads(read_utf8(ROOT / "enterprise-u2-u3.browser-vectors.json"))
        filename = cls.vectors["source_filename"]
        if filename != "SYN-HR-LV-04173-青禾演示员工假期管理办法.md":
            raise ValueError("来源文件名不能漂移")
        cls.source = read_utf8(ROOT / filename)
        cls.sections = {
            match[0]: (match[1], match[2])
            for match in re.findall(r"^### (\d+\.\d+) ([^\n]+)\n([\s\S]*?)(?=^#{1,3} |\Z)", cls.source, re.M)
        }

    def test_synthetic_and_manual_only(self):
        self.assertEqual(self.vectors["origin"], "synthetic")
        self.assertEqual(self.vectors["baseline"], "8b8903d")
        self.assertFalse(self.vectors["dataset_import"])
        self.assertIn("SYN-HR-LV-04173", self.source)

    def test_all_expected_facts_are_present_under_their_own_section(self):
        self.assertEqual(set(self.sections), {"1.1", "1.2", "2.1"})
        for case in self.vectors["cases"]:
            for turn in case["turns"]:
                for expected in turn["expect"]:
                    with self.subTest(case=case["id"], input=turn["input"], subject=expected["subject"]):
                        title, body = self.sections[expected["section"]]
                        self.assertIn(expected["subject"], title)
                        for phrase in expected["required"]:
                            self.assertIn(phrase, body)

    def test_u2_order_and_isolated_follow_ups(self):
        case = self.vectors["cases"][0]
        self.assertEqual(case["id"], "U2")
        self.assertEqual([[e["section"] for e in t["expect"]] for t in case["turns"]], [
            ["1.1", "2.1"], ["1.1"], ["2.1"],
        ])
        self.assertIn("前者", case["turns"][1]["input"])
        self.assertIn("后者", case["turns"][2]["input"])

    def test_u3_keeps_regular_and_probation_separate(self):
        case = self.vectors["cases"][1]
        self.assertEqual(case["id"], "U3")
        self.assertEqual([[e["section"] for e in t["expect"]] for t in case["turns"]], [
            ["1.1"], ["1.2"],
        ])
        self.assertNotEqual(case["turns"][0]["expect"][0]["required"], case["turns"][1]["expect"][0]["required"])

    def test_comparison_requires_both_citations_with_correct_ownership(self):
        answers = {case["id"]: case for case in self.vectors["cases"]}
        self.assertEqual(len(answers), len(self.vectors["cases"]))
        self.assertEqual(set(answers), {"U2", "U3", "U3-A", "U3-B"})
        turn, = answers["U3-A"]["turns"]
        self.assertEqual(turn["citation_sections"], ["1.1", "1.2"])
        regular, probation = turn["expect"]
        self.assertEqual((regular["subject"], regular["section"]), ("正式员工年假", "1.1"))
        self.assertEqual(regular["required"], ["10 天", "提前 3 个工作日"])
        self.assertEqual((probation["subject"], probation["section"]), ("试用期员工年假", "1.2"))
        self.assertEqual(probation["required"], ["3 天", "提前 1 个工作日"])
        self.assertIn("按分句及主语", turn["matching"])

    def test_unsupported_rollover_is_not_a_numeric_fact_or_fake_empty_retrieval(self):
        case = self.vectors["cases"][3]
        self.assertEqual(case["id"], "U3-B")
        self.assertNotRegex(self.source, "结转|跨年")
        turn, = case["turns"]
        self.assertIn("年假跨年结转的上限", turn["input"])
        self.assertEqual(turn["expect"], [])
        self.assertEqual(turn["citation_sections"], [])
        policy = turn["answer_policy"]
        self.assertEqual(policy["kind"], "insufficient_source")
        self.assertIn("未说明", policy["required_meaning"])
        self.assertTrue(policy["forbid_claimed_limit"])
        self.assertTrue(policy["forbid_unrelated_policy_citation"])
        self.assertFalse(policy["exact_wording"])
        self.assertEqual(set(case["trace_check"]), {
            "not_inspected", "not_executed", "executed_zero_results", "executed_insufficient_results",
        })
        self.assertNotEqual(case["trace_check"]["not_executed"], case["trace_check"]["executed_zero_results"])

    def test_refresh_and_evidence_scope(self):
        for case in self.vectors["cases"]:
            self.assertTrue(case["fresh_session"])
            self.assertEqual(case["after_refresh"]["expected_turns"], len(case["turns"]))
            self.assertTrue(case["after_refresh"]["no_duplicates"])
        self.assertTrue(self.vectors["page_should"])
        self.assertTrue(self.vectors["page_must_not"])
        self.assertIn("同一请求或 Trace ID", self.vectors["trace_check"])


if __name__ == "__main__":
    unittest.main()
