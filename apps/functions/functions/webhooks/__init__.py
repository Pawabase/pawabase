"""Webhooks, both ways: telling other services what happened here (``send``), and taking what they tell us (``verify``).

They have their own address, ``/webhooks/v1``, and run beside Functions because both are queued work: an own service would cost a project its memory
again, for the same queue.
"""
