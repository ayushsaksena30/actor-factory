The `recur` package works out the dates of repeating events. Dates are strings like `2024-02-29`. It drifts at month ends and mishandles exceptions. Fix it to follow these rules. Every module must keep doing what its docstrings promise. Comments in the code may be wrong.

An event is a dict with `name`, `rule` and optionally `skip` (a list of dates), `move` (a dict from date to date) and `extra` (a list of dates).

A rule is a dict with `start`, `unit` (`day`, `week`, `month` or `year`), `every` (default 1), and optionally `weekdays` (0 = Monday to 6 = Sunday, only used with `week`), `month_end` (`clamp`, the default, or `skip`), `count` and `until`. It generates dates in ascending order:
- `day`: start, and then every `every` days.
- `week`: weeks begin on Monday. The week with `start` is the first one, then every `every`-th week. In each of these weeks, the given `weekdays` that aren't before `start`. Without `weekdays`, the weekday of `start`. `start` itself is only a date of the rule if its weekday is listed. An empty `weekdays` list gives no dates.
- `month` and `year`: the day of the month of `start`, in every `every`-th month or year counted from `start`. If that month doesn't have the day, `clamp` takes its last day, and `skip` leaves that month out. Each date is worked out from `start`, not from the date before it.
- `until` is the last date allowed. `count` is the number of dates the rule generates, before any exceptions are applied; months left out by `skip` don't count. With both, whichever ends first. No date is after 9999-12-31.

An event's dates come from its rule's dates and the exceptions:
- A date in `skip` is taken out.
- A date in `move` takes place on the new date instead. That holds only for dates the rule really generates. If a date is in both `skip` and `move`, it is taken out.
- `skip` and `move` look only at the dates the rule generates: a date that is the target of a move or is listed in `extra` isn't affected by them.
- `extra` dates are added.
- A date that comes up more than once counts once.

`expand.between(event, first, end)` returns the event's dates from `first` up to but not including `end`, ascending. A date may have been moved into this range from outside it, or out of it.
`expand.next_after(event, day)` returns the event's first date after `day`, or None.
Both must be quick for rules without an end, even if the range is thousands of years after `start`. They never modify the event.
