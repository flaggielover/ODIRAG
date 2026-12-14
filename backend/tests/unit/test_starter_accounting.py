from prometheus_client import CollectorRegistry

from app.services.starters import Evidence, propose
from app.starter_metrics import StarterMetrics, record_attempt, record_usage


def test_bounded_preflight_tokens_and_charges():
    reg = CollectorRegistry()
    metrics = StarterMetrics(reg)
    with metrics.activate():
        record_attempt("llm")
        record_usage(
            "llm", {"usage": {"prompt_tokens": 17, "completion_tokens": 12, "cost": "0.001"}}
        )
        record_attempt("embedding")
        record_usage("embedding", {})
        record_attempt("unknown_user_value")
    record_attempt("llm")
    assert (
        reg.get_sample_value(
            "odirag_starter_tokens_total", {"operation": "llm", "kind": "total_tokens"}
        )
        == 29
    )
    assert reg.get_sample_value("odirag_starter_cost_total", {"operation": "llm"}) == 0.001
    assert reg.get_sample_value("odirag_starter_remote_calls_total", {"operation": "llm"}) == 1
    assert reg.get_sample_value("odirag_starter_remote_calls_total", {"operation": "other"}) == 1
    assert (
        reg.get_sample_value(
            "odirag_starter_unreported_total", {"operation": "embedding", "field": "cost"}
        )
        == 1
    )


def test_subject_and_historical_deadline():
    def ask(title, content):
        return propose(Evidence(1, "policy", 1, title, "url", "chunk", content, None, None))

    expired = ask("制造业创新奖励办法", "申报截止日期为2020年5月20日。")
    assert expired and "历史" in expired.query and "2020" not in expired.query
    assert not ask("制造业创新奖励办法", "申报截止日期为2月30日。")
    for topic in ("制造业创新", "现代农业"):
        item = ask(topic + "奖励办法", "对研发投入给予补贴，单个项目最高200万元。")
        assert item and topic in item.query and "200" not in item.query
