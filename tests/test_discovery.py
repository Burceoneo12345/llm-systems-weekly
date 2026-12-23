import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import digest
import papers
import upstream


class PaperRelevanceTest(unittest.TestCase):
    def test_low_precision_formats_and_rlx_systems_are_discovered(self):
        relevant = [
            ("Microscaling W4A4 training for large language models", ""),
            ("NVFP4 grouped GEMM for MoE on Ascend NPUs", ""),
            ("Partial rollouts reduce long-tail stragglers in RLHF", ""),
            ("GB300 kernel libraries for MXFP8 inference", ""),
        ]
        irrelevant = [
            ("Rewarding honest reasoning: a reinforcement learning guide for LLMs", ""),
            ("Prompt engineering for vision-language models", ""),
        ]
        for title, body in relevant:
            with self.subTest(title=title):
                self.assertTrue(papers._relevant(title, body))
        for title, body in irrelevant:
            with self.subTest(title=title):
                self.assertFalse(papers._relevant(title, body))

    def test_next_run_uses_the_categories_and_terms_in_its_own_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            shutil.copytree(ROOT / "scripts", checkout / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
            (checkout / "PROMPT.md").write_text(
                "# 周报提示词\n\n## 检索方法\n\n论文扫描 cs.IR。\n"
                "- A 类会议主会包括 [ExampleConf](https://openalex.org/S1234)、OSDI。\n"
                "其他来源包括 [OtherConf](https://openalex.org/S9999)。\n"
                "| 维度 | 关键词 |\n| --- | --- |\n| 数值格式 | ExampleFormat |\n"
                "| 训练环节 | example training |\n| 推理环节 | example serving |\n| 硬件与生态 | ExampleChip |\n"
                "\n## 如何筛选和写作\n\n1. 每期 8 条，代码与论文各 4 条。\n"
            )
            check = """
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import digest, papers, upstream, warnings

assert digest.ISSUE_SIZE == upstream.ISSUE_SIZE == 8

def read(url):
    if "api.openalex.org" in url:
        return b'{"results":[]}'
    if "export.arxiv.org" in url:
        return b'<feed><totalResults>0</totalResults></feed>'
    return b'<OAI-PMH><error code="noRecordsMatch"/></OAI-PMH>'
with warnings.catch_warnings(record=True) as notices, patch.object(papers, "_read", side_effect=read) as api:
    papers.collect_papers(datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 2, tzinfo=timezone.utc))
assert any("ExampleConf 未配置官网入口" in str(w.message) for w in notices)
assert any("osdi26/technical-sessions" in call.args[0] for call in api.call_args_list)
queries = [parse_qs(urlsplit(call.args[0]).query) for call in api.call_args_list]
assert [q["set"] for q in queries if "set" in q] == [["cs:cs:IR"]]
assert any("primary_location.source.id:S1234" in q.get("filter", [""])[0] for q in queries)
assert "S9999" not in papers.CCF_A_VENUES
assert all("from_publication_date:2025-01-02" in q["filter"][0] for q in queries if "filter" in q)
assert any("cat:cs.IR" in q.get("search_query", [""])[0] and "202501020000" in q["search_query"][0] for q in queries)
assert papers._relevant("ExampleFormat for LLMs", "")
assert papers._relevant("GEMM kernels for ExampleChip", "")
item = dict(title="Support ExampleFormat", source="PyTorch", status="已合并", date="2026-01-02",
            url="https://github.com/pytorch/pytorch/pull/1", body="")
assert upstream._rank(item) > upstream._rank(dict(item, title="Support another format"))
assert "低精度" in digest.rank(item)[1]
assert digest.rank(dict(item, title="GEMM kernels for ExampleChip", source="arXiv"))[0] > 0
"""
            subprocess.run([sys.executable, "-c", check], cwd=checkout / "scripts", check=True)

    def test_all_conferences_are_checked_before_openalex_even_on_failure(self):
        self.assertEqual(set(papers.CONFERENCES), set(papers.LISTS))
        calls = []

        def read(url):
            calls.append(url)
            if url.startswith("https://api.openalex.org/"):
                return b'{"results":[]}'
            raise OSError("offline")

        with patch.object(papers, "_read", side_effect=read), self.assertWarnsRegex(papers.AnnualPaperWarning, "OSDI"):
            papers.collect_papers(datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 2, tzinfo=timezone.utc))
        split = next(i for i, url in enumerate(calls) if "api.openalex.org" in url)
        for template in papers.LISTS.values():
            self.assertIn(template.format(year=2026, yy="26", micro=59), calls[:split])
        self.assertTrue(all("primary_location.source.id" in url for url in calls[split:]))
        self.assertIn("TPDS", papers.CCF_A_VENUES.values())

    def test_main_decisions_survive_openalex_outage_and_respect_cutoff(self):
        event = dict(name="FP4 RL training", sourceurl="https://openreview.net/group?id=NeurIPS.cc/2026/Conference",
                     paper_url="https://openreview.net/forum?id=1",
                     virtualsite_url="/virtual/2026/poster/1", decision="Accept (poster)")
        other = dict(event, paper_url=None)
        events = [event, dict(event, name="FP4 RL oral", virtualsite_url="/virtual/2026/oral/2"),
                  dict(other, sourceurl=event["sourceurl"] + "/Workshop", name="FP4 workshop"),
                  dict(other, decision="Reject", name="FP4 rejected"),
                  dict(other, sourceurl=event["sourceurl"].replace("Conference", "Position_Paper_Track"), name="FP4 position")]

        def read(url):
            if "/2026/Dates" in url:
                return b"""<td title="Paper Author Notifications">Date</td><td><span>Sep 24 '26 (Anywhere on Earth)</span>"""
            if "neurips-2026" in url:
                return json.dumps(dict(count=len(events), results=events)).encode()
            raise OSError("offline")

        start = datetime(2026, 9, 20, tzinfo=timezone.utc)
        self.assertEqual(papers.official_list("NeurIPS", 2026, read, start), [])
        with patch.object(papers, "CONFERENCES", ["NeurIPS"]), patch.object(papers, "_read", side_effect=read), \
             patch.object(papers, "_published_papers", side_effect=RuntimeError("offline")), self.assertWarns(papers.AnnualPaperWarning):
            items = papers.collect_papers(start, datetime(2026, 10, 1, tzinfo=timezone.utc))
        self.assertEqual([item["title"] for item in items], [event["name"]])
        self.assertEqual(items[0]["acceptance_url"], "https://neurips.cc/virtual/2026/poster/1")
        self.assertNotIn("review", items[0])

    def test_early_acceptance_and_shared_list_links(self):
        html = b"""<title>HPCA 2027</title><td>Notification</td><td>November 6 2026</td>
        <h3>Accepted Papers</h3><h4><a href="#x" class="anchor-link">FP4 LLM training</a></h4>
        <h4><a href="#y" class="anchor-link">NVFP4 quantization</a></h4>"""
        with tempfile.TemporaryDirectory() as directory, patch.object(digest, "REPORTS", Path(directory)), \
             patch.object(papers, "CONFERENCES", ["HPCA"]), patch.object(digest, "collect_upstream", return_value=[]), \
             patch.object(papers, "_read", return_value=html), patch.object(papers, "_published_papers", return_value=[]):
            bundle = Path(directory) / "out.json"
            digest.collect(bundle, "2026-12-21T09:00:00+08:00")
            result = json.loads(bundle.read_text())
        self.assertTrue(any("HPCA 2026" in note for note in result["notes"]))
        self.assertEqual([p["year"] for p in result["items"]], [2027])
        self.assertEqual([p["title"] for p in result["paper_reserve"]], ["NVFP4 quantization"])
        self.assertNotEqual(papers.paper_key(result["items"][0]["url"]),
                            papers.paper_key(result["paper_reserve"][0]["url"]))

    def test_conditional_acceptance_needs_final_confirmation(self):
        page = b'conditional on the approval<li><b>LLM training</b></li><li><b>LLM serving</b></li>'
        schedule = b'<li>LLM training [<a href="https://dl.acm.org/doi/10.1145/example">paper</a>]'
        rows = papers.official_list("SOSP", 2026, lambda url: schedule if "schedule" in url else page,
                                    datetime(2026, 12, 21, tzinfo=timezone.utc))
        self.assertNotIn("review", rows[0])
        self.assertIn("有条件录用", rows[1]["review"])

    def test_acl_requires_long_volume_and_program_excludes_industry(self):
        end = datetime(2026, 12, 21, tzinfo=timezone.utc)
        main = b'<p><strong>Long</strong><br /><em>A</em></p><p><strong>Short</strong><br /><em>B</em></p>'
        volume = b'<a href="/2026.acl-long.1/">Long</a><a href="/2026.acl-short.1/">Short</a>'
        acl = papers.official_list("ACL", 2026, lambda url: volume if "anthology" in url else main, end)
        self.assertEqual([item["title"] for item in acl], ["Long"])
        program = (b'<h4 class="panel-title">Session 1A</h4><div class="paper-title">Main</div>'
                   b'<h4 class="panel-title">Session 2B Industry</h4><div class="paper-title">Industry</div>')
        for venue in ("ASPLOS", "ISCA", "MICRO"):
            self.assertEqual([p["title"] for p in papers.official_list(venue, 2026, lambda url: program, end)], ["Main"])

    def test_merge_keeps_official_link_and_separates_unverified_records(self):
        page = b'<li><b>FP4: LLM Training</b><br /><li><b>FP8 LLM inference</b><br />'
        published = dict(title="FP4 LLM training", source="SOSP", status="CCF A 类会议论文", ccf_a=True,
                         body="LLM training", url="https://doi.org/10.1234/fp4", date="2026-09-10T00:00:00+08:00")
        extra = dict(published, title="Other LLM inference", url="https://doi.org/10.1234/other")
        with tempfile.TemporaryDirectory() as directory, patch.object(digest, "REPORTS", Path(directory)), \
             patch.object(papers, "CONFERENCES", ["SOSP"]), patch.object(digest, "collect_upstream", return_value=[]), \
             patch.object(papers, "_read", side_effect=lambda url: page if "/2026/" in url else b""), \
             patch.object(papers, "_published_papers", return_value=[published, extra]):
            bundle = Path(directory) / "out.json"
            digest.collect(bundle, "2026-12-21T09:00:00+08:00")
            result = json.loads(bundle.read_text())
        self.assertEqual([p["title"] for p in result["items"]], ["FP4: LLM Training"])
        self.assertIn("sigops.org", result["items"][0]["acceptance_url"])
        self.assertEqual(result["items"][0]["publication_url"], published["url"])
        self.assertCountEqual([p["title"] for p in result["paper_review"]], ["FP8 LLM inference", extra["title"]])
        self.assertTrue(all(not p["ccf_a"] for p in result["paper_review"]))

    def test_publication_venue_and_date_come_from_the_published_record(self):
        start, end = datetime(2025, 11, 26, tzinfo=timezone.utc), datetime(2026, 11, 26, tzinfo=timezone.utc)
        title = "Quantization for LLM inference"
        location = {"source": {"id": "https://openalex.org/S1", "type": "conference", "display_name": "TestConf"},
                    "is_published": True, "raw_source_name": "TestConf", "landing_page_url": "https://doi.org/10.1234/paper"}
        work = {"display_name": title, "publication_date": "2026-03-10", "primary_location": location,
                "type": "conference-paper", "abstract_inverted_index": {"LLM": [0], "inference": [1]},
                "locations": [{"landing_page_url": "http://arxiv.org/abs/2601.00001v2"}]}
        workshop = {**location, "raw_source_name": "TestConf Workshops", "landing_page_url": "https://doi.org/10.1234/workshop"}
        journal = {**location, "source": {"id": "https://openalex.org/S2", "type": "journal", "display_name": "TestJournal"},
                   "landing_page_url": "https://doi.org/10.1234/journal"}
        works = [work, dict(work, primary_location=workshop), dict(work, primary_location=journal, type="article"),
                 dict(work, primary_location=dict(journal, is_published=False, landing_page_url="https://doi.org/10.1234/submitted"), type="article"),
                 dict(work, publication_date="2025-11-25", primary_location=dict(location, landing_page_url="https://doi.org/10.1234/old"))]
        with patch.object(papers, "CCF_A_VENUES", {"S1": "TestConf", "S2": "TestJournal"}), \
             patch.object(papers, "_read", return_value=json.dumps({"results": works}).encode()):
            selected = papers._published_papers(start, end)
        self.assertEqual([p["status"] for p in selected], ["CCF A 类会议论文", "CCF A 类期刊论文"])
        self.assertEqual(selected[0]["preprint"], "https://arxiv.org/abs/2601.00001")
        leap = datetime(2024, 2, 29, 9, tzinfo=timezone.utc)
        self.assertEqual(papers.paper_since(leap), datetime(2023, 2, 28, tzinfo=timezone.utc))


class OpenPullWatchListTest(unittest.TestCase):
    def test_one_active_repository_can_supply_a_full_issue(self):
        repo = "vllm-project/vllm"
        pulls = [{"id": str(n), "title": f"LLM quantization {n}", "url": f"https://github.com/{repo}/pull/{n}",
                  "date": "2026-11-24T18:00:00Z", "source": "vLLM", "status": "已合并"} for n in range(35)]
        with patch.dict(upstream.REPOSITORIES, {repo: "vLLM"}, clear=True), \
             patch.object(upstream, "_pulls", return_value=pulls), patch.object(upstream, "_open_pulls", return_value=[]), \
             patch.object(upstream, "_releases", return_value=[]), \
             patch.object(upstream, "_github", side_effect=lambda query, ids: {"nodes": [{"id": i, "bodyText": ""} for i in ids]}):
            candidates = upstream.collect_upstream(datetime(2026, 11, 23, tzinfo=timezone.utc),
                                                   datetime(2026, 11, 25, tzinfo=timezone.utc))
        self.assertEqual(len(candidates), 30)

    def test_title_must_name_a_format_or_training_path(self):
        for title in ("Add NVFP4 W4A16 MoE backend", "Async GRPO rollout with weight sync",
                      "Fix FP8 dequantization in the PPO actor"):
            with self.subTest(title=title):
                self.assertTrue(upstream._watched(title))
        for title in ("Fix typo in README", "Bump vllm to 0.33.0", "Add FP8 GEMM path", "Speed up rollout packing"):
            with self.subTest(title=title):
                self.assertFalse(upstream._watched(title))

    def test_open_pulls_keep_one_in_window(self):
        start = datetime(2026, 11, 20, tzinfo=timezone.utc)
        end = datetime(2026, 11, 26, tzinfo=timezone.utc)
        nodes = [
            {"id": "a", "title": "Add NVFP4 W4A16 MoE backend", "url": "https://github.com/vllm-project/vllm/pull/1",
             "mergedAt": None, "createdAt": "2026-11-23T10:00:00Z"},
            {"id": "b", "title": "MXFP4 grouped GEMM for GRPO rollout", "url": "https://github.com/vllm-project/vllm/pull/2",
             "mergedAt": None, "createdAt": "2026-11-24T10:00:00Z"},
            {"id": "c", "title": "Fix typo in README", "url": "https://github.com/vllm-project/vllm/pull/3",
             "mergedAt": None, "createdAt": "2026-11-24T10:00:00Z"},
            {"id": "d", "title": "NVFP4 support", "url": "https://github.com/vllm-project/vllm/pull/4",
             "mergedAt": None, "createdAt": "2026-11-18T10:00:00Z"},
        ]
        with patch.object(upstream, "_github", return_value={"search": {"issueCount": len(nodes), "nodes": nodes}}) as query:
            found = upstream._open_pulls("vllm-project/vllm", start, end)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["status"], "未合并")
        self.assertEqual(found[0]["source"], "vLLM")
        self.assertIn(found[0]["url"], {nodes[0]["url"], nodes[1]["url"]})
        issued = query.call_args.kwargs["query"]
        self.assertIn("is:pr is:open created:2026-11-20T00:00:00Z..2026-11-26T00:00:00Z", issued)
        # GitHub search returns nothing for a query with more than five OR operators.
        self.assertLessEqual(issued.count(" OR "), 5)
        self.assertEqual(query.call_count, 1)

    def test_training_repos_get_the_weight_sync_group(self):
        start = datetime(2026, 11, 20, tzinfo=timezone.utc)
        end = datetime(2026, 11, 26, tzinfo=timezone.utc)
        page = {"search": {"issueCount": 0, "nodes": []}}
        with patch.object(upstream, "_github", return_value=page) as query:
            upstream._open_pulls("verl-project/verl", start, end)
        self.assertEqual(query.call_count, len(upstream.OPEN_GROUPS))
        self.assertIn('"weight sync"', query.call_args_list[1].kwargs["query"])

    def test_merge_queue_repositories_are_read_from_branch_history(self):
        start = datetime(2026, 11, 20, tzinfo=timezone.utc)
        end = datetime(2026, 11, 26, tzinfo=timezone.utc)
        history = {"repository": {"defaultBranchRef": {"target": {"history": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [
                {"committedDate": "2026-11-24T10:00:00Z", "messageHeadline": "[Inductor] NVFP4 scaled mm template for CUDA (#200893)"},
                {"committedDate": "2026-11-24T11:00:00Z", "messageHeadline": "[Inductor] NVFP4 scaled mm template for CUDA (#200893)"},
                {"committedDate": "2026-11-24T12:00:00Z", "messageHeadline": "Fix CI flakiness (#200894)"},
                {"committedDate": "2026-11-25T12:00:00Z", "messageHeadline": "Direct push without a pull request"},
                {"committedDate": "2026-11-19T12:00:00Z", "messageHeadline": "Old INT4 kernel (#200000)"},
            ]}}}}}
        pulls = {"repository": {"p200893": {"id": "n1", "title": "[Inductor] NVFP4 scaled mm template for CUDA",
                                           "url": "https://github.com/pytorch/pytorch/pull/200893",
                                           "mergedAt": "2026-11-24T10:00:00Z"},
                                "p200894": {"id": "n2", "title": "Fix CI flakiness",
                                            "url": "https://github.com/pytorch/pytorch/pull/200894",
                                            "mergedAt": "2026-11-24T12:00:00Z"}}}

        def github(document, **variables):
            return pulls if "pullRequest(number" in document else history
        with patch.object(upstream, "_github", side_effect=github):
            found = list(upstream._commit_pulls("pytorch/pytorch", start, end))
        self.assertEqual([item["url"] for item in found], [pulls["repository"]["p200893"]["url"],
                                                           pulls["repository"]["p200894"]["url"]])
        self.assertEqual(found[0]["status"], "已合并")
        self.assertEqual(found[0]["date"], "2026-11-24T10:00:00Z")


class OpenPullSelectionTest(unittest.TestCase):
    def test_open_pulls_are_demoted_capped_and_not_the_lead(self):
        def item(number, title, status):
            return {"url": f"https://github.com/vllm-project/vllm/pull/{number}", "title": title, "source": "vLLM",
                    "status": status, "body": "", "date": "2026-11-24T18:00:00Z"}
        merged = item(1, "AsyncGRPO rollout training", "已合并")
        first = item(2, "NVFP4 W4A16 MoE backend for GRPO rollout", "未合并")
        second = item(3, "MXFP4 W4A16 MoE backend for GRPO rollout", "未合并")
        self.assertGreater(digest.rank(merged)[0], 5)
        self.assertLess(digest.rank(first)[0], digest.rank(dict(first, status="已合并"))[0])
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "sources.json"
            with patch.object(digest, "REPORTS", Path(directory)), \
                 patch.object(digest, "collect_papers", return_value=[]), \
                 patch.object(digest, "collect_upstream", return_value=[second, first, merged]), \
                 patch.object(digest, "source_link", return_value=""):
                digest.collect(bundle, "2026-11-26T09:00:00+08:00")
            self.assertEqual(list(Path(directory).glob("*.md")), [])
            selected = json.loads(bundle.read_text())["items"]
        self.assertEqual([entry["status"] for entry in selected], ["已合并", "未合并"])
        self.assertEqual(selected[0]["url"], merged["url"])


class BalancedSelectionTest(unittest.TestCase):
    @staticmethod
    def code(number, score, status="已合并", repo="vllm-project/vllm"):
        return {"url": f"https://github.com/{repo}/pull/{number}", "title": f"code {number}", "source": repo.split("/")[1],
                "status": status, "body": "", "date": "2026-11-24T18:00:00Z", "score_hint": score}

    @staticmethod
    def paper(number, score):
        return {"url": f"https://doi.org/10.1234/{number}", "title": f"paper {number}", "source": "OSDI",
                "status": "CCF A 类会议论文", "ccf_a": True, "body": "", "date": "2026-11-24T18:00:00Z", "score_hint": score}

    def select(self, items):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "sources.json"
            with patch.object(digest, "REPORTS", Path(directory)), \
                 patch.object(digest, "collect_papers", return_value=[]), \
                 patch.object(digest, "collect_upstream", return_value=items), \
                 patch.object(digest, "source_link", return_value=""), \
                 patch.object(digest, "rank", side_effect=lambda item: (item["score_hint"], ["低精度"])):
                digest.collect(bundle, "2026-11-26T09:00:00+08:00")
            data = json.loads(bundle.read_text())
        return data["items"], data["notes"]

    def test_thirty_stories_split_evenly_with_the_best_first(self):
        code = [self.code(n, 50 - n) for n in range(20)]
        code[0]["status"], code[1]["status"] = "未合并", "未合并"
        papers = [self.paper(n, 35 - n) for n in range(20)]
        selected, notes = self.select(code + papers)
        self.assertEqual(len(selected), 30)
        self.assertEqual(sum(digest.is_paper(item) for item in selected), 15)
        # Both open PRs outscore the merged work, yet only the first is kept and it goes last.
        self.assertEqual(selected[0]["url"], "https://github.com/vllm-project/vllm/pull/2")
        self.assertEqual(selected[-1]["url"], "https://github.com/vllm-project/vllm/pull/0")
        self.assertTrue(all(item["score"] >= digest.STANDARD for item in selected))
        self.assertEqual([item["status"] for item in selected].count("未合并"), 1)
        self.assertEqual(selected[-1]["status"], "未合并")
        self.assertFalse(any("不足" in note for note in notes))

    def test_short_class_is_topped_up_from_the_other_and_noted(self):
        selected, notes = self.select([self.paper(1, 15), self.paper(2, 14)] + [self.code(n, 50 - n) for n in range(32)])
        self.assertEqual(len(selected), 30)
        self.assertEqual(sum(digest.is_paper(item) for item in selected), 2)
        self.assertTrue(any("未能做到各半" in note for note in notes))

    def test_unqualified_papers_never_fill_slots_or_extend_the_code_window(self):
        preprint = dict(self.paper(1, 100), url="https://arxiv.org/abs/2601.00001v1", source="arXiv",
                        status="预印本 v1", ccf_a=False)
        journal = dict(self.paper(2, 100), source="TPDS", status="CCF A 类期刊论文")
        workshop = dict(self.paper(3, 100), source="OSDI Workshop", status="会议论文", ccf_a=False)
        published = dict(self.paper(4, 6), date="2025-11-26T00:00:00+08:00")
        old = dict(self.paper(5, 100), date="2025-11-25T23:59:59+08:00")
        future = dict(self.paper(6, 100), date="2026-11-26T09:01:00+08:00")
        old_pr = dict(self.code(19, 100), date="2026-03-10T00:00:00Z")
        other = dict(self.paper(7, 100), source="Other", status="期刊论文", ccf_a=False)
        selected, _ = self.select([preprint, journal, workshop, published, old, future, old_pr, other])
        self.assertEqual([item["url"] for item in selected], [journal["url"], published["url"]])

    def test_lower_ranked_candidates_fill_a_short_class_before_topping_up(self):
        items = ([self.code(n, 40 - n) for n in range(13)] + [self.paper(n, 35 - n) for n in range(13)]
                 + [self.code(n, 3) for n in range(20, 24)] + [self.paper(n, 4) for n in range(20, 24)])
        selected, notes = self.select(items)
        self.assertEqual(len(selected), 30)
        self.assertEqual(sum(digest.is_paper(item) for item in selected), 15)
        self.assertEqual(sum(item["score"] < digest.STANDARD for item in selected), 4)
        self.assertTrue(any("30 条" in note and "排名靠后" in note for note in notes))
        self.assertFalse(any("未能做到各半" in note for note in notes))

    def test_fewer_than_thirty_reports_what_exists(self):
        selected, notes = self.select([self.code(1, 9), self.paper(1, 9)])
        self.assertEqual(len(selected), 2)
        self.assertTrue(any("仅有 2 条" in note for note in notes))


if __name__ == "__main__":
    unittest.main()
