"""Issues: every failure on the platform, grouped by what went wrong, with a life of its own.

The platform already records each request, job, flow run, webhook delivery and mail it handles. This package turns the failures among
them into issues, the way an error tracker does:

* :mod:`fingerprint` decides when two failures are the same problem (the same kind of error, in the same place, with the same message
  once ids, numbers and quoted values are taken out);
* :mod:`sources` reads new failures from each table, a window at a time;
* :mod:`store` counts them against their issues, opens new ones, and reopens resolved ones that fail again (regressions);
* :mod:`collector` is the sweep the scheduler runs every minute, with its read positions;
* :mod:`alerts` emails an environment's recipients about new issues and regressions, one message per pass;
* :mod:`queries` reads issues for Studio and the API; :mod:`triage` changes them (resolve, ignore, reopen, assign, delete).

Nothing is added to the request path: issues are read from what is already written, so a busy API pays nothing for them.
"""
