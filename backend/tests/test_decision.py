"""Tests for bounded advisory decisions and their deterministic fallback."""

from unittest import TestCase
from unittest.mock import Mock

from app.cognition.decision import FALLBACK_VERSION, DecisionSelector
from app.contracts.ports import DecisionModel, DecisionRequest, DecisionResult, ModelLimits


def request(context="Inspect SOURCE.", *, candidate_ids=("source", "semantic"), max_selected=1,
            max_input_bytes=1024, max_requests=1):
    return DecisionRequest(
        purpose="retrieval", context=context, candidate_ids=candidate_ids, max_selected=max_selected,
        limits=ModelLimits(max_input_bytes=max_input_bytes, max_output_tokens=32, max_requests=max_requests),
    )


def proposal(selected=("semantic",), *, mode="model", reason="matched", version="stub-1"):
    return DecisionResult(
        selected_ids=selected, reason_code=reason, mode=mode, model_version=version, duration_ms=999_999,
    )


class DecisionTests(TestCase):
    def test_fallback_matches_explicit_ids_in_candidate_order(self):
        selector = DecisionSelector()
        result = selector.select(request("Inspect semantic with SOURCE."))
        self.assertEqual(result.selected_ids, ("source",))
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.model_version, FALLBACK_VERSION)
        fallback, provider = selector.health()
        self.assertEqual(fallback.state, "available")
        self.assertEqual(provider.state, "unavailable")

    def test_fallback_abstains_without_an_explicit_match(self):
        selector = DecisionSelector()
        result = selector.select(request("Read documentation.source or resources."))
        self.assertEqual(result.selected_ids, ())
        self.assertEqual(result.mode, "abstained")
        self.assertEqual(result.model_version, FALLBACK_VERSION)

    def test_provider_receives_typed_limits_and_valid_recommendation_is_advisory(self):
        provider = Mock(spec=DecisionModel)
        provider.select.return_value = proposal()
        selector = DecisionSelector(provider)
        self.assertEqual(selector.health()[1].state, "configured")
        decision = request()
        result = selector.select(decision)
        provider.select.assert_called_once_with(decision)
        self.assertEqual(result.selected_ids, ("semantic",))
        self.assertEqual(result.mode, "model")
        self.assertEqual(result.model_version, "stub-1")
        self.assertNotEqual(result.duration_ms, 999_999)
        self.assertEqual(selector.health()[1].state, "available")

    def test_unknown_or_malformed_provider_results_are_replaced_whole(self):
        malformed = [
            proposal(("source", "outside")),
            proposal(("Semantic",)),
            proposal(("source", "source")),
            proposal(("source", "semantic")),
            proposal(("source",), mode="abstained"),
            proposal(("source",), reason="sensitive provider text"),
            proposal(("source",), version=None),
            DecisionResult.model_construct(),
            {"selected_ids": ("semantic",)},
        ]
        for response in malformed:
            with self.subTest(response=response):
                provider = Mock(spec=DecisionModel)
                provider.select.return_value = response
                selector = DecisionSelector(provider)
                result = selector.select(request())
                self.assertEqual(result.selected_ids, ("source",))
                self.assertEqual(result.mode, "fallback")
                self.assertEqual(result.reason_code, "provider_invalid")
                self.assertEqual(selector.health()[1].state, "unavailable")
                provider.select.assert_called_once()

    def test_valid_provider_abstention_is_preserved(self):
        provider = Mock(spec=DecisionModel)
        provider.select.return_value = proposal((), mode="abstained")
        result = DecisionSelector(provider).select(request())
        self.assertEqual(result.selected_ids, ())
        self.assertEqual(result.mode, "abstained")
        self.assertEqual(result.model_version, "stub-1")

    def test_provider_exception_falls_back_without_leaking_details_or_retrying(self):
        provider = Mock(spec=DecisionModel)
        provider.select.side_effect = TimeoutError("sensitive endpoint")
        selector = DecisionSelector(provider)
        result = selector.select(request())
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.reason_code, "provider_error")
        self.assertNotIn("sensitive endpoint", repr(selector.health()))
        provider.select.assert_called_once()

    def test_invalid_or_over_budget_requests_never_reach_the_provider(self):
        provider = Mock(spec=DecisionModel)
        selector = DecisionSelector(provider)
        duplicate = request(candidate_ids=("source", "SOURCE"))
        self.assertEqual(selector.select(duplicate).reason_code, "invalid_candidates")
        oversized = request("é" * 80, max_input_bytes=250)
        self.assertLess(len(oversized.model_dump_json()), 250)
        self.assertGreater(len(oversized.model_dump_json().encode("utf-8")), 250)
        self.assertEqual(selector.select(oversized).reason_code, "input_limit")
        no_budget = selector.select(request(max_requests=0))
        self.assertEqual(no_budget.mode, "fallback")
        self.assertEqual(no_budget.reason_code, "provider_budget_exhausted")
        provider.select.assert_not_called()
