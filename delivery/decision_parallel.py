"""Dispatch independent, prevalidated requests. Only the caller accesses persistence."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass

from .provider import ProviderError, temporary_provider_failure


@dataclass(frozen=True)
class MemberRequest:
    stage: str
    label: str
    encoded: str
    options: dict

    def claim(self):
        return self.stage, self.label, self.options['connection']

    def send(self, generate_reply):
        return generate_reply([{'role': 'user', 'content': self.encoded}], **self.options)


def dispatch(requests, generate_reply, public_output, before_step, before_batch,
             check_deadline, remaining_time, on_result=None, *, on_interruption=None):
    """None means a new note prevented the batch claim. No request was sent."""
    if not requests:
        return []
    executor = ThreadPoolExecutor(max_workers=min(3, len(requests)), thread_name_prefix='roundtable-member')
    pending = []
    try:
        if before_batch is not None:
            check_deadline()
            if before_batch([request.claim() for request in requests]) is False:
                return None
        for request in requests:
            check_deadline()
            # Do not dispatch additional paid requests once an earlier request
            # has already failed; in-flight requests are never replayed.
            if any(future.done() and future.exception() is not None for _, _, future in pending):
                # Stop dispatching immediately. The wait loop below decides
                # whether the original failure permits saving in-flight peers.
                break
            if before_batch is None:
                before_step(*request.claim())
            future = executor.submit(copy_context().run, request.send, generate_reply)
            pending.append((request.stage, request.label, future))
        unfinished = {entry[2] for entry in pending}
        outputs = {}
        while unfinished:
            done, unfinished = wait(unfinished, timeout=max(0, remaining_time()), return_when=FIRST_COMPLETED)
            if not done:
                raise ProviderError('本轮讨论达到10分钟时间上限；尚未完成的核验保留在记录中。')
            for stage, _label, future in pending:
                if future in done and (error := future.exception()) is not None:
                    if on_interruption is None or not temporary_provider_failure(error):
                        raise error
                    # A transient network failure is local to this member. No
                    # more calls are launched. The owner still has to confirm
                    # any continuation, and each write rechecks cancellation.
                    on_interruption(stage, error)
            for stage, label, future in pending:
                if future not in done or future.exception() is not None:
                    continue
                check_deadline()
                output = public_output(future.result())
                if on_result:
                    on_result(stage, label, output)
                outputs[stage] = output
        return [outputs[stage] for stage, _label, _future in pending if stage in outputs]
    finally:
        # Requests already sent may still finish and incur charges. They never
        # write state and are not replayed after a failure or cancellation.
        executor.shutdown(wait=False, cancel_futures=True)
