import pytest

from agent_consistency import (
    OutcomeResult,
    OutcomeVerificationError,
    VerificationContext,
    VerifierRegistry,
    WorkflowRun,
    all_of,
    any_of,
    verify_outcome,
)


def test_standalone_outcome_verifier_returns_result():
    result = verify_outcome("ticket_exists", lambda: True)

    assert result.name == "ticket_exists"
    assert result.passed is True
    assert result.reason == "postcondition passed"


def test_failed_outcome_is_recorded_before_raise():
    run = WorkflowRun("outcome-run")

    with pytest.raises(OutcomeVerificationError):
        with run.step("refund-agent", "issue_refund", step_id="refund") as step:
            step.verify_outcome(
                "refund_settled",
                lambda: False,
                failure_reason="refund status is pending, not settled",
            )

    [receipt] = run.receipts()
    assert receipt.status == "failed"
    assert receipt.outcomes[0].passed is False
    assert "pending" in receipt.outcomes[0].reason


def test_record_mode_captures_failed_outcome_without_raising():
    run = WorkflowRun("record-run", on_violation="record")

    with run.step("refund-agent", "issue_refund", step_id="refund") as step:
        result = step.verify_outcome("refund_settled", lambda: False)

    [receipt] = run.receipts()
    assert result.passed is False
    assert receipt.status == "failed"
    assert receipt.issues[0].code == "outcome_failed"


@pytest.mark.parametrize("value", [{"status": "pending"}, "false", 1, None, []])
def test_non_boolean_check_result_is_rejected(value):
    result = verify_outcome("refund_settled", lambda: value)

    assert result.passed is False
    assert "invalid verification result" in result.reason
    assert result.details["invalid_result_type"] == type(value).__name__


def test_truthy_response_cannot_pass_financial_gate():
    run = WorkflowRun("invalid-result")

    with pytest.raises(OutcomeVerificationError):
        with run.step("agent", "refund", criticality="financial") as step:
            step.verify_outcome("refund_settled", lambda: {"status": "pending"})

    [receipt] = run.receipts()
    assert receipt.status == "failed"
    assert receipt.outcomes[0].passed is False
    assert receipt.policy_decisions[0]["mode"] == "fail_closed"


def test_result_with_non_boolean_passed_field_is_rejected():
    malformed = OutcomeResult(name="refund_settled", passed="false")
    result = verify_outcome("refund_settled", lambda: malformed)

    assert result.passed is False
    assert result.details["invalid_result_type"] == "str"


def test_valid_structured_result_is_preserved():
    expected = OutcomeResult(name="completed", passed=True, details={"id": "rf_1"})

    assert verify_outcome("completed", lambda: expected) is expected


def test_verification_does_not_evaluate_arbitrary_truthiness():
    class UnsafeTruthiness:
        def __bool__(self):
            raise AssertionError("must not evaluate truthiness")

    result = verify_outcome("completed", UnsafeTruthiness)

    assert result.passed is False
    assert "invalid verification result" in result.reason


@pytest.mark.parametrize("value", [True, {"status": "pending"}, OutcomeResult("done", "yes")])
def test_custom_verifier_requires_valid_outcome_result(value):
    class InvalidVerifier:
        name = "done"

        def run(self):
            return value

    run = WorkflowRun("invalid-custom-verifier")
    with pytest.raises(OutcomeVerificationError):
        with run.step("agent", "refund", criticality="financial") as step:
            step.verify_outcome_with(InvalidVerifier())

    [receipt] = run.receipts()
    assert receipt.status == "failed"
    assert receipt.outcomes[0].passed is False
    assert receipt.policy_decisions[0]["mode"] == "fail_closed"


def test_registry_and_combinators_reject_truthy_non_boolean_results():
    registry = VerifierRegistry()
    registry.register("malformed", lambda context: {"status": "pending"})
    run = WorkflowRun("registry-result", on_violation="record")

    with run.step("agent", "verify") as step:
        context = VerificationContext(name="combined", receipt=step.receipt)
        assert step.verify_with(registry, "malformed").passed is False
        assert all_of("combined", lambda ctx: True, lambda ctx: "false")(context).passed is False
        assert any_of("combined", lambda ctx: False, lambda ctx: "false")(context).passed is False
        assert any_of("combined", lambda ctx: True, lambda ctx: "false")(context).passed is True

    assert run.receipts()[0].status == "failed"
