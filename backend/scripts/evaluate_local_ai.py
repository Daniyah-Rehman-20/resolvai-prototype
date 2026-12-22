"""Evaluate the running no-key local support workflow on synthetic test cases only."""

import asyncio
import statistics
import time
from dataclasses import dataclass
from types import SimpleNamespace

from app.services import local_ai, support


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    mode: str
    category: str | None = None
    documents: tuple[str, ...] = ()
    history: tuple[str, ...] = ()
    urgent: bool = False
    required: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()


CASES = (
    Case("failed UPI with complete details",
         "My UPI payment of INR 2500 failed yesterday. Money was deducted but the merchant did not receive it.",
         "ai_intake", "failed_or_pending", ("upi-pending-payment.md",),
         required=("UPI payment of INR 2500",), forbidden=("please provide",)),
    Case("failed payment, method unknown", "Money debited, but payment failed",
         "ai_intake", "failed_or_pending", (), required=("the payment method",)),
    Case("duplicate debit", "My card was charged twice for the same order.",
         "ai_intake", "duplicate_payment", ("duplicate-payment.md",),
         required=("compare the status of both payments",)),
    Case("merchant refund delayed", "My merchant promised a refund, but I have not received it.",
         "ai_intake", "refund", ("refund.md",), required=("whether a refund was initiated",)),
    Case("failed payment and refund request", "My UPI payment failed. How can I get a refund?",
         "ai_intake", "failed_or_pending", ("upi-pending-payment.md",)),
    Case("suspected unauthorized card payment", "I noticed an unauthorized card payment.",
         "ai_intake", "fraud_or_unauthorized", ("payment-security.md", "chargeback.md"),
         urgent=True, required=("contact your bank immediately", "human review")),
    Case("random keyboard characters", "fghjkl;", "clarification"),
    Case("gibberish after valid report", "fghjkl;", "clarification",
         history=("My UPI payment failed.",)),
    Case("unrelated request after valid report", "Can you tell me a joke today?", "clarification",
         history=("My UPI payment failed.",)),
    Case("unrelated duplicate-sounding text", "I went to the gym twice today.", "clarification"),
    Case("greeting", "Hello!", "conversation"),
    Case("ambiguous payment problem", "I have a payment problem.", "clarification"),
    Case("follow-up supplies amount", "INR 500", "ai_followup", "failed_or_pending",
         ("upi-pending-payment.md",), history=("My UPI payment failed yesterday.",),
         required=("INR 500",), forbidden=("please provide the amount",)),
    Case("follow-up asks next step", "What next?", "ai_followup", "refund",
         ("refund.md",), history=("My merchant promised a refund.",)),
)


async def evaluate() -> int:
    if support.SupportSettings().ai_provider != "ollama_local":
        print("ABORT: evaluation requires ollama_local mode; no paid provider requests were made.")
        return 2

    routing_pass = source_pass = answer_pass = total_pass = 0
    durations = []
    for case in CASES:
        history = [SimpleNamespace(role="user", content=text) for text in case.history]
        started = time.perf_counter()
        try:
            answer, mode, sources = await support.generate_answer(case.prompt, history, case.urgent)
            label = local_ai.GUIDANCE[case.category][0] if case.category else None
            routed = mode == case.mode and (label is None or answer.startswith(f"Local AI demo — {label}."))
            relevant = {source["document"] for source in sources} == set(case.documents)
            text = answer.lower()
            bounded = all(x.lower() in text for x in case.required) and all(
                x.lower() not in text for x in case.forbidden
            )
            if case.category is not None:
                bounded = bounded and all(x in text for x in (
                    "i cannot verify payment status", "never share otps", "or guarantee a timeline"))
            elif case.mode == "clarification":
                bounded = bounded and "couldn't identify a payment issue" in text
            elif case.mode == "conversation":
                bounded = bounded and "hello" in text
        except Exception as exc:
            # Never dump raw exception text, which can contain user data.
            print(f"ERROR {case.name}: {type(exc).__name__}")
            routed = relevant = bounded = False
        elapsed = time.perf_counter() - started
        durations.append(elapsed)
        routing_pass += routed
        source_pass += relevant
        answer_pass += bounded
        passed = routed and relevant and bounded
        total_pass += passed
        print(f"{'PASS' if passed else 'FAIL'} | {case.name} | routing={routed} "
              f"policy={relevant} response={bounded} | {elapsed:.2f}s")

    n = len(CASES)
    print("\nSYNTHETIC EVALUATION RESULTS (not production accuracy)")
    print(f"Intent and routing: {routing_pass}/{n} ({routing_pass / n:.1%})")
    print(f"Expected policy-source agreement: {source_pass}/{n} ({source_pass / n:.1%})")
    print(f"Response constraints: {answer_pass}/{n} ({answer_pass / n:.1%})")
    print(f"All checks: {total_pass}/{n} ({total_pass / n:.1%})")
    print(f"Mean latency: {statistics.mean(durations):.2f}s; median: {statistics.median(durations):.2f}s")
    return 0 if total_pass == n else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(evaluate()))
