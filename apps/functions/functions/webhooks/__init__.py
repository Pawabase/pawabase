"""Webhooks, both ways, at their own address: ``/webhooks/v1``.

They run beside functions because both are queued work: a service of their own would cost a project its memory again, for the same queue.
"""
