-- The light chain became the background chain: a task routed to it says so in the words the owner now reads, and a resumed leg finds its role by that exact text (`core/subagents/route.role_of_run`).
UPDATE runs SET route_why = 'effort=light → background models' WHERE route_why = 'effort=light → models.light';
