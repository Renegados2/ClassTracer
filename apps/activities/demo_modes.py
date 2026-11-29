"""Demo content for the level modes (apps/levels/modes): one activity per mode.

Each level is a normal level (inputs + reference solution in Python, expected outputs
computed by the engine) plus `mode` and `form`: the values a teacher would type in that
mode's settings form. The seeder sends them through the mode's own form and validator, so
the configs are exactly what the level editor would save. `extra` holds more Python whose
blocks the level must allow (the snippet students see, the target construct, …).
No simulated play: the mode answers aren't block programs.
"""

from .demo_data import EASY, HARD, MEDIUM


def mode_level(name, description, inputs, solution, mode, form, extra=(), distractors=()):
    return {
        "name": name,
        "description": description,
        "inputs": inputs,
        "solution": solution.strip("\n"),
        "mistakes": [],
        "extra": [e.strip("\n") for e in extra],
        "distractors": list(distractors),
        "mode": mode,
        "form": {k: (v.strip("\n") if isinstance(v, str) else v) for k, v in form.items()},
    }


MODE_ACTIVITIES = [
    # ------------------------------------------------------------- fill_condition
    {
        "owner": "teacher",
        "title": "Fill the gaps: conditions",
        "description": "Medium · The program is almost done: choose or build the missing conditions.",
        "difficulty": MEDIUM,
        "students": ["student", "anna.vidal", "julia.roca", "laia.martinez", "clara.mas", "ona.prats", "nil.camps"],
        "levels": [
            mode_level(
                "Let the big ones through",
                "Only values greater than 9 may reach the output belt. Pick the right condition.",
                [[3, 12, 9, 15, 10, 1]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 9:
        CT_OUTPUT_1.append(v)
""",
                "fill_condition",
                {
                    "prompt": "Only values greater than 9 go through. 9 itself stays behind!",
                    "snippet_code": """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if ...:
        CT_OUTPUT_1.append(v)
""",
                    "slots_text": "v > 9* | v >= 9 | v < 9 | v == 9",
                    "cases_text": "4, 9, 20, 11\n9, 9, 10",
                },
            ),
            mode_level(
                "Countdown",
                "Read a number and count down to 1. Build the loop's condition.",
                [[5]],
                """
n = CT_INPUT_1.pop(0)
while n > 0:
    CT_OUTPUT_1.append(n)
    n = n - 1
""",
                "fill_condition",
                {
                    "prompt": "Count down from the number on the belt, stopping after 1.",
                    "snippet_code": """
n = CT_INPUT_1.pop(0)
while ...:
    CT_OUTPUT_1.append(n)
    n = n - 1
""",
                    "slots_text": "build: n | >, <, == | 0, 1 | n > 0",
                    "cases_text": "3\n1",
                },
            ),
            mode_level(
                "Even or odd bins",
                "Test: two gaps. Keep the belt running, and send even values to belt 1, odd values to belt 2.",
                [[4, 7, 10, 3, 6, 1]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v % 2 == 0:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v)
""",
                "fill_condition",
                {
                    "prompt": "Even values go to the first belt, odd values to the second.",
                    "snippet_code": """
while ...:
    v = CT_INPUT_1.pop(0)
    if ...:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v)
""",
                    "slots_text": "len(CT_INPUT_1) > 0* | v > 0\nv % 2 == 0* | v % 2 == 1 | v > 2",
                    "cases_text": "2, 5, 8\n9, 11",
                },
            ),
        ],
    },
    # ------------------------------------------------------------- fix_bug
    {
        "owner": "lfernandez",
        "title": "Bug hunt",
        "description": "Medium · Each program has one bug. Change only the marked part to fix it.",
        "difficulty": MEDIUM,
        "students": ["emma.lopez", "irene.castro", "adria.pons", "max.vila", "guillem.sala", "lucia.ortega", "sara.ruiz"],
        "levels": [
            mode_level(
                "Double trouble",
                "Every value should leave twice as big, but the machine adds instead.",
                [[1, 4, 7, 10]],
                """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)
""",
                "fix_bug",
                {
                    "bug_type": "operator",
                    "snippet_code": """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)  # fix
""",
                    "tests": "3, 5 => 6, 10\n0, 8 => 0, 16",
                },
            ),
            mode_level(
                "The missing tenth row",
                "The times table should go from 1× to 10×, but the last row never appears.",
                [[3]],
                """
n = CT_INPUT_1.pop(0)
i = 1
while i <= 10:
    CT_OUTPUT_1.append(n * i)
    i = i + 1
""",
                "fix_bug",
                {
                    "bug_type": "off_by_one",
                    "snippet_code": """
n = CT_INPUT_1.pop(0)
i = 1
while i < 10:  # fix: condition
    CT_OUTPUT_1.append(n * i)
    i = i + 1
""",
                    "tests": "6 => 6, 12, 18, 24, 30, 36, 42, 48, 54, 60",
                },
            ),
            mode_level(
                "Only positives, please",
                "Test: the filter should let positive values through, but it does the opposite.",
                [[5, -3, 8, -1, 2]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 0:
        CT_OUTPUT_1.append(v)
""",
                "fix_bug",
                {
                    "bug_type": "inverted_condition",
                    "snippet_code": """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v < 0:  # fix: condition
        CT_OUTPUT_1.append(v)
""",
                    "tests": "-4, 7, -2, 9 => 7, 9",
                },
            ),
        ],
    },
    # ------------------------------------------------------------- predict_output
    {
        "owner": "jgarcia",
        "title": "Read the program: predict the output",
        "description": "Easy · Don't build anything: read the program and predict what comes out.",
        "difficulty": EASY,
        "students": ["marc.soler", "pol.ferrer", "biel.navarro", "hugo.sanchez", "martina.gil", "eric.molina", "carla.font"],
        "levels": [
            mode_level(
                "Sum and product",
                "Two numbers go in. What two values come out?",
                [[3, 4]],
                """
a = CT_INPUT_1.pop(0)
b = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(a + b)
CT_OUTPUT_1.append(a * b)
""",
                "predict_output",
                {
                    "prompt": "Which two values end up on the output belt?",
                    "inputs": "6, 7",
                    "snippet_code": """
a = CT_INPUT_1.pop(0)
b = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(a + b)
CT_OUTPUT_1.append(a * b)
""",
                    "answer_type": "final",
                },
            ),
            mode_level(
                "Trace the loop",
                "Follow the loop step by step: what are i and total each time one of them changes?",
                [[4]],
                """
n = CT_INPUT_1.pop(0)
total = 0
i = 1
while i <= n:
    total = total + i
    i = i + 1
CT_OUTPUT_1.append(total)
""",
                "predict_output",
                {
                    "prompt": "Fill in the table: the values of i and total after each change.",
                    "inputs": "5",
                    "snippet_code": """
n = CT_INPUT_1.pop(0)
total = 0
i = 1
while i <= n:
    total = total + i
    i = i + 1
CT_OUTPUT_1.append(total)
""",
                    "answer_type": "steps",
                    "track": "i, total",
                },
            ),
            mode_level(
                "Which belt?",
                "Test: big values go one way, small values are doubled and go the other way.",
                [[8, 2, 6, 5]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 5:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v * 2)
""",
                "predict_output",
                {
                    "prompt": "What is on each output belt at the end?",
                    "inputs": "9, 1, 7, 3, 6",
                    "snippet_code": """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 5:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v * 2)
""",
                    "answer_type": "final",
                },
            ),
        ],
    },
    # ------------------------------------------------------------- convert_construct
    {
        "owner": "lfernandez",
        "title": "Same result, different loop",
        "description": "Hard · The programs work. Rewrite them with another kind of loop and keep the result.",
        "difficulty": HARD,
        "students": ["anna.vidal", "clara.mas", "emma.lopez", "adria.pons", "irene.castro", "oriol.marti", "julia.roca"],
        "levels": [
            mode_level(
                "Five stars, no while",
                "This program uses a while loop and a counter. Do the same with a repeat (for) loop.",
                [],
                """
for _ in range(5):
    CT_OUTPUT_1.append("*")
""",
                "convert_construct",
                {
                    "snippet_code": """
i = 0
while i < 5:
    CT_OUTPUT_1.append("*")
    i = i + 1
""",
                    "source": "while",
                    "target": "for",
                    "test_cases": "",
                },
                extra=["""
i = 0
while i < 5:
    CT_OUTPUT_1.append("*")
    i = i + 1
"""],
            ),
            mode_level(
                "Count up with while",
                "Read n and write 1, 2, … n. Replace the repeat loop with a while loop.",
                [[4]],
                """
n = CT_INPUT_1.pop(0)
i = 1
while i <= n:
    CT_OUTPUT_1.append(i)
    i = i + 1
""",
                "convert_construct",
                {
                    "snippet_code": """
n = CT_INPUT_1.pop(0)
i = 1
for _ in range(n):
    CT_OUTPUT_1.append(i)
    i = i + 1
""",
                    "source": "for",
                    "target": "while",
                    "test_cases": '[{"inputs": {"CT_INPUT_1": [2]}, "expected_outputs": {"CT_OUTPUT_1": [1, 2]}}, '
                    '{"inputs": {"CT_INPUT_1": [6]}, "expected_outputs": {"CT_OUTPUT_1": [1, 2, 3, 4, 5, 6]}}]',
                },
                extra=["""
n = CT_INPUT_1.pop(0)
i = 1
for _ in range(n):
    CT_OUTPUT_1.append(i)
    i = i + 1
"""],
            ),
            mode_level(
                "Add up n values",
                "Test: the first value says how many follow. Add them up, with a while loop instead of repeat.",
                [[3, 4, 10, 6]],
                """
n = CT_INPUT_1.pop(0)
total = 0
k = 0
while k < n:
    total = total + CT_INPUT_1.pop(0)
    k = k + 1
CT_OUTPUT_1.append(total)
""",
                "convert_construct",
                {
                    "snippet_code": """
n = CT_INPUT_1.pop(0)
total = 0
for _ in range(n):
    total = total + CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(total)
""",
                    "source": "for",
                    "target": "while",
                    "test_cases": '[{"inputs": {"CT_INPUT_1": [2, 7, 8]}, "expected_outputs": {"CT_OUTPUT_1": [15]}}]',
                },
                extra=["""
n = CT_INPUT_1.pop(0)
total = 0
for _ in range(n):
    total = total + CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(total)
"""],
            ),
        ],
    },
]
