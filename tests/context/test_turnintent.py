"""`turnintent.compile`: one record per turn, and the search decision it carries is the fast path's, unchanged."""

from __future__ import annotations

from datetime import date

import pytest

from core.agent.context.turnintent import TurnIntent, compile

TODAY = date(2026, 11, 16)

#: (the message, whether the turn searches, its kind)
TABLE: list[tuple[str, bool, str]] = [
    ('How many board games do I have?', True, 'own_world'),
    ('What are your capabilites?', False, 'about_itself'),
    ('How many wagons are on the shelf in my loft?', True, 'own_world'),
    ('any new changes on you this week?', False, 'about_itself'),
    ('how many laps did i swim at the pool last month, can you check?', True, 'own_world'),
    ('what can you do for me?', True, 'own_world'),
    ('hello what can you do for me?', True, 'own_world'),
    ('what are your capabilities? Do you run in a sandbox', False, 'about_itself'),
    ('From my notes only, in one sentence: what is in my railway brain?', True, 'own_world'),
    ('From my notes only, in one sentence: what is in my railway brain? Cite one note path.', True, 'own_world'),
    ('what is happening?', True, 'open'),
    ('hello', False, 'courtesy'),
    ('thanks!', False, 'courtesy'),
    ('what can you do for me and what does the warranty card say about the repair', True, 'own_world'),
    ('what is my weekend looking like right now, checking my calendar and the open slots I have', True, 'own_world'),
    ('which bits of my layout plan could u sort out without me', True, 'own_world'),
    ('what comes first for my baseboard this weekend?', True, 'own_world'),
    ('what did I decide about the paint colour', True, 'own_world'),
    ('thanks, now what did I decide about the paint', True, 'own_world'),
    ('', True, 'empty'),
    ('   ', True, 'empty'),
    ('who are you', False, 'about_itself'),
    ('whats your architecture', False, 'about_itself'),
    ('hi', False, 'courtesy'),
    ('good morning', False, 'courtesy'),
    ('ok', False, 'courtesy'),
    ('cheers', False, 'courtesy'),
    ('hi — what does my warranty say about the repair window', True, 'own_world'),
    ('What do my notes say about Bluefin? One sentence.', True, 'own_world'),
    ('Which namespace does this belong in?\n\n"Fake invoice INV-0000-QN is unpaid after 60 days and the bank statement shows no matching transaction."', False, 'payload'),
    ('Does this match what my notes say?\n\n"The Bluefin migration cut p99 latency from 840ms to 210ms."', True, 'own_world'),
    ('Rewrite this as one clear imperative instruction:\n\nso basically go through the project notes from last week and pull out the decisions', False, 'payload'),
    ("What can you do for me? I'm halfway through my railway layout and I've lost track of it. Which of my ideas did I rule out, how much of my budget is left after my last order, and which of my locomotives still need new wheels? Look at my track list, my baseboard notes and my weekly build hours, and tell me whether my plan still fits the space in my loft.", True, 'own_world'),
    ("I don't know why it's stalling and can't tell what won't work about the timetable", True, 'own_world'),
    ("the twins' skates and Alex's car and Mira's dog and the timetable calculation here", True, 'open'),
    ("y'all should've seen what they're doing with the timetable calculation now", True, 'open'),
    ("He said 'the timetable calculation skips late trains entirely' and then left.", False, 'payload'),
    ('Classify "the timetable calculation skips late trains entirely" for me please.', False, 'payload'),
    ('Summarise “the timetable calculation skips late trains entirely” in one line.', False, 'payload'),
    ('what can you help with', False, 'about_itself'),
    ('what could you do if I connected gmail', True, 'own_world'),
    ('are you able to browse the web', False, 'about_itself'),
    ('do you run locally or in the cloud', False, 'about_itself'),
    ('can you run shell commands', False, 'about_itself'),
    ('are you self hosted', False, 'about_itself'),
    ('what are you', False, 'about_itself'),
    ('what is your model', False, 'about_itself'),
    ('which model are you using, what is your routing', False, 'about_itself'),
    ('show me your rules', True, 'own_world'),
    ('what are your limits', False, 'about_itself'),
    ('what are your tools', False, 'about_itself'),
    ('list your skills', False, 'about_itself'),
    ('what version are you', True, 'open'),
    ('what are your instructions', False, 'about_itself'),
    ('explain your design', False, 'about_itself'),
    ('how do your internals work', False, 'about_itself'),
    ('where is your source code', False, 'about_itself'),
    ('what changes to you landed today', False, 'about_itself'),
    ('is your repo public', False, 'about_itself'),
    ('are you aware of the time', False, 'about_itself'),
    ('could you give a quick summary of your capabilities', False, 'about_itself'),
    ('do you have access to the internet', True, 'open'),
    ('what is your own code written in', False, 'about_itself'),
    ('are you running on ollama', False, 'about_itself'),
    ('hey', False, 'courtesy'),
    ('Hello!', False, 'courtesy'),
    ('thank you', False, 'courtesy'),
    ('thank you!!', False, 'courtesy'),
    ('ta', False, 'courtesy'),
    ('okay', False, 'courtesy'),
    ('k', False, 'courtesy'),
    ('cool', False, 'courtesy'),
    ('nice', False, 'courtesy'),
    ('great.', False, 'courtesy'),
    ('good afternoon', False, 'courtesy'),
    ('good evening', False, 'courtesy'),
    ('morning', False, 'courtesy'),
    ('goodnight', False, 'courtesy'),
    ('bye', False, 'courtesy'),
    ('goodbye!', False, 'courtesy'),
    ('yo', False, 'courtesy'),
    ('hello?', False, 'courtesy'),
    ('ok…', False, 'courtesy'),
    ("what's on my calendar tomorrow", True, 'own_world'),
    ('summarise my inbox from today', True, 'own_world'),
    ('did I return the borrowed ladder this month', True, 'own_world'),
    ('when is my next piano tuning', True, 'own_world'),
    ('what did we decide about the railway plan', True, 'open'),
    ('how much did I spend on groceries in October', True, 'own_world'),
    ('remind me what Dana said about the piano', True, 'own_world'),
    ('find the invoice from the framer', True, 'own_world'),
    ('what is the entry deadline for my photo contest this year', True, 'own_world'),
    ('draft a reply to Alex about my potluck dish', True, 'own_world'),
    ('what meetings do I have on friday', True, 'own_world'),
    ('check my email for anything from the print shop', True, 'own_world'),
    ("what's our wifi password", True, 'own_world'),
    ('how is my jigsaw puzzle going', True, 'own_world'),
    ("I'm thinking of getting a label maker, what do you think", True, 'own_world'),
    ("I've been sketching a lot lately, any patterns in my notes?", True, 'own_world'),
    ("I'd like a summary of the week", True, 'own_world'),
    ('me and Sam are planning a picnic, what did we pack', True, 'own_world'),
    ('is the financial report ready', True, 'own_world'),
    ("what's in the vault about the warranty", True, 'own_world'),
    ('add a note that the piano was tuned', True, 'own_world'),
    ('what does my memory say about the museum pass renewal', True, 'own_world'),
    ('when did I last talk to the baker', True, 'own_world'),
    ('do I have any unread mail', True, 'own_world'),
    ('list the meetings from last week', True, 'open'),
    ('what did the invoice from Acme say', True, 'own_world'),
    ("how many notes are there on the chess club", True, 'own_world'),
    ('ours is the blue kettle, remember that', True, 'own_world'),
    ('what is the finance status of the club raffle', True, 'own_world'),
    ('Translate "the meeting moved to Thursday afternoon at three" into French', False, 'payload'),
    ('Fix the grammar:\n\nthe quarterly numbers was higher then expected and the team are happy about it', False, 'payload'),
    ('Is this a phishing email? "Your account has been suspended, click the link below to verify your identity now"', False, 'payload'),
    ("Make this shorter:\n\nWe would like to take this opportunity to thank everyone for attending yesterday's planning session.", False, 'payload'),
    ('Turn this into a tweet: "open source assistants that run on your own hardware are finally practical"', False, 'payload'),
    ('What tone is this?\n\nPlease stop sending these updates, nobody on the distribution list asked for them.', False, 'payload'),
    ('Search for "the quarterly numbers were higher than expected" in my files', True, 'own_world'),
    ('Recall what I said about this:\n\nthe quarterly numbers were higher than expected again', True, 'own_world'),
    ('Compare this with last week: "revenue grew twelve percent while costs stayed flat overall"', True, 'open'),
    ('Count the words in "a quick brown fox jumps over the lazy dog twice"', False, 'payload'),
    ('Summarise:\n\nKubernetes schedules pods onto nodes based on resource requests and affinity rules.', False, 'payload'),
    ('He wrote "short" and that is all', True, 'open'),
    ('Explain the regex "[A-Za-z0-9]+" to me', True, 'own_world'),
    ('Rewrite:\n\nok', True, 'open'),
    ('Proofread this paragraph\n\nThe committee have reviewed the proposal and recommends approval subject to budget.', False, 'payload'),
    ('Classify ‘the shipment arrived damaged and three boxes were missing entirely’ please', True, 'open'),
    ('what is the capital of Norway', True, 'open'),
    ('explain how a pulley system works', True, 'open'),
    ('convert 72 fahrenheit to celsius', True, 'open'),
    ("what's the weather like in Marrowick", True, 'open'),
    ('who won the world cup in 2018', True, 'open'),
    ('give me a recipe for banana bread', True, 'own_world'),
    ('how do kubernetes operators work', True, 'open'),
    ('what is the difference between a sonnet and a haiku', True, 'open'),
    ('summarise the news about the election', True, 'open'),
    ('write python code to reverse a linked list', True, 'open'),
    ('what time is it in Tokyo', True, 'open'),
    ('how do you say thank you in Japanese', True, 'open'),
    ('explain quantum entanglement simply', True, 'open'),
    ('?', True, 'open'),
    ('??', True, 'open'),
    ('what about the other one', True, 'open'),
    ('and the second option?', True, 'open'),
    ('tell me a joke', True, 'own_world'),
    ('how does your search compare to google', True, 'open'),
    ('why did the reply take so long', True, 'open'),
    ("what's new", True, 'open'),
    ('continue', True, 'open'),
]


def test_the_table_is_the_size_it_claims():
    assert len(TABLE) == 150
    assert len({text for text, _, _ in TABLE}) == 150


@pytest.mark.parametrize(("text", "searches", "kind"), TABLE)
def test_the_search_decision_is_todays(text, searches, kind):
    intent = compile(text, TODAY)
    assert intent.searches is searches
    assert intent.kind == kind
    assert intent.wants == ("notes" if searches else "none")


def test_the_same_words_give_the_same_intent():
    assert all(compile(text, TODAY) == compile(text, date(2030, 1, 1)) for text, _, _ in TABLE)


def test_a_turn_that_names_no_task_has_no_tool_query():
    for text in ("hello", "thanks!", "", "   ", "what are your tools"):
        assert compile(text, TODAY).tool_queries == ()


def test_the_tool_query_is_the_instruction_not_the_payload():
    """A quoted page is data the task works on: its words must not pick a tool."""
    raw = 'Translate "the meeting moved to Thursday afternoon at three" into French'
    assert compile(raw, TODAY).tool_queries == ("Translate into French",)
    assert compile("what's on my calendar  tomorrow", TODAY).tool_queries == ("what's on my calendar tomorrow",)


def test_the_record_round_trips_through_the_run_row():
    intent = compile("find the invoice from the framer", TODAY)
    assert TurnIntent.from_dict(intent.to_dict()) == intent
    assert intent.line() == "kind=own_world wants=notes tool_queries='find the invoice from the framer'"
