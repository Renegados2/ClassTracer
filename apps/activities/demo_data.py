"""Content for `manage.py seed_demo`: teachers, students, activities and levels.

Every level is written as a Python solution (converted to blocks by apps/engine/pycode.py);
expected outputs are computed by running it in the engine, never typed by hand. `mistakes`
are realistic wrong programs students write for that level; the seeder runs them for real
to produce failed attempts. Difficulty drives how often simulated students get stuck.
"""

EASY, MEDIUM, HARD = "easy", "medium", "hard"

# username, first name, last name. Passwords are the username (demo data).
TEACHERS = [
    ("teacher", "Marta", "Puig"),
    ("jgarcia", "Jordi", "Garcia"),
    ("lfernandez", "Laura", "Fernández"),
]

# username, first name, last name, skill (0..1: how quickly they find the right program)
STUDENTS = [
    ("student", "Pau", "Serra", 0.70),
    ("anna.vidal", "Anna", "Vidal", 0.90),
    ("marc.soler", "Marc", "Soler", 0.55),
    ("julia.roca", "Júlia", "Roca", 0.80),
    ("pol.ferrer", "Pol", "Ferrer", 0.40),
    ("laia.martinez", "Laia", "Martínez", 0.75),
    ("arnau.costa", "Arnau", "Costa", 0.60),
    ("clara.mas", "Clara", "Mas", 0.85),
    ("biel.navarro", "Biel", "Navarro", 0.35),
    ("ona.prats", "Ona", "Prats", 0.65),
    ("nil.camps", "Nil", "Camps", 0.50),
    ("emma.lopez", "Emma", "López", 0.95),
    ("hugo.sanchez", "Hugo", "Sánchez", 0.45),
    ("martina.gil", "Martina", "Gil", 0.70),
    ("eric.molina", "Èric", "Molina", 0.60),
    ("carla.font", "Carla", "Font", 0.80),
    ("joan.riera", "Joan", "Riera", 0.30),
    ("noa.bosch", "Noa", "Bosch", 0.75),
    ("adria.pons", "Adrià", "Pons", 0.85),
    ("lucia.ortega", "Lucía", "Ortega", 0.55),
    ("max.vila", "Max", "Vila", 0.65),
    ("irene.castro", "Irene", "Castro", 0.90),
    ("oriol.marti", "Oriol", "Martí", 0.50),
    ("sara.ruiz", "Sara", "Ruiz", 0.40),
    ("guillem.sala", "Guillem", "Sala", 0.70),
]


def level(name, description, inputs, solution, mistakes=(), distractors=()):
    return {
        "name": name,
        "description": description,
        "inputs": inputs,
        "solution": solution.strip("\n"),
        "mistakes": [m.strip("\n") for m in mistakes],
        "distractors": list(distractors),
    }


ACTIVITIES = [
    # ---------------------------------------------------------------- EASY (Marta Puig)
    {
        "owner": "teacher",
        "title": "Getting started: moving values",
        "description": "Easy · First steps with the conveyor belts: read values, write them, repeat.",
        "difficulty": EASY,
        "students": ["student", "anna.vidal", "marc.soler", "julia.roca", "pol.ferrer", "laia.martinez", "arnau.costa", "clara.mas", "biel.navarro"],
        "levels": [
            level(
                "First delivery",
                "Three boxes arrive on the input belt. Move each one to the output belt, in the same order.",
                [[4, 8, 15]],
                """
CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
""",
                mistakes=[
                    """
CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
""",
                ],
            ),
            level(
                "Swap the pair",
                "Two values arrive. Write them to the output in the opposite order.",
                [[3, 9]],
                """
a = CT_INPUT_1.pop(0)
b = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(b)
CT_OUTPUT_1.append(a)
""",
                mistakes=[
                    """
a = CT_INPUT_1.pop(0)
b = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(a)
CT_OUTPUT_1.append(b)
""",
                    """
CT_OUTPUT_1.append(b)
CT_OUTPUT_1.append(a)
""",
                ],
            ),
            level(
                "Add one",
                "Every value on the belt must leave one bigger. The belt can be long: use a loop.",
                [[2, 7, 0, 11, 5, 9]],
                """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)
""",
                mistakes=[
                    """
CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)
""",
                    """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)
""",
                ],
                distractors=["repeat"],
            ),
            level(
                "Triple it",
                "Test: write every value multiplied by three.",
                [[1, 4, 6, 10, 3]],
                """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 3)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)
""",
                    """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 3)
""",
                ],
                distractors=["repeat"],
            ),
        ],
    },
    # ---------------------------------------------------------------- MEDIUM (Marta Puig)
    {
        "owner": "teacher",
        "title": "Decisions on the belt",
        "description": "Medium · Use if / else to decide what happens to each value.",
        "difficulty": MEDIUM,
        "students": ["student", "anna.vidal", "julia.roca", "laia.martinez", "clara.mas", "ona.prats", "nil.camps", "emma.lopez"],
        "levels": [
            level(
                "Only positives",
                "Let through only the values greater than zero. Zero is not positive!",
                [[5, -3, 0, 8, -1, 2, 0, 7]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 0:
        CT_OUTPUT_1.append(v)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v >= 0:
        CT_OUTPUT_1.append(v)
""",
                    """
while len(CT_INPUT_1) > 0:
    if CT_INPUT_1.pop(0) > 0:
        CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
""",
                ],
            ),
            level(
                "Sort into bins",
                "Even values go to the first output belt, odd values to the second.",
                [[4, 7, 10, 3, 6, 1, 9, 2]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v % 2 == 0:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v % 2 == 1:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_2.append(v)
""",
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v % 2 == 0:
        CT_OUTPUT_1.append(v)
    CT_OUTPUT_2.append(v)
""",
                ],
            ),
            level(
                "Speed limit",
                "No value may leave faster than 10: write 10 for anything above it, the value itself otherwise.",
                [[4, 12, 10, 25, 7, 11]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 10:
        CT_OUTPUT_1.append(10)
    else:
        CT_OUTPUT_1.append(v)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 10:
        CT_OUTPUT_1.append(v)
    else:
        CT_OUTPUT_1.append(10)
""",
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > 10:
        CT_OUTPUT_1.append(10)
""",
                ],
            ),
            level(
                "Bigger of two",
                "Two belts run side by side. For each pair, write the bigger value.",
                [[3, 9, 4, 6, 1], [5, 2, 4, 8, 0]],
                """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_2.pop(0)
    if a > b:
        CT_OUTPUT_1.append(a)
    else:
        CT_OUTPUT_1.append(b)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_1.pop(0)
    if a > b:
        CT_OUTPUT_1.append(a)
    else:
        CT_OUTPUT_1.append(b)
""",
                    """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_2.pop(0)
    if a < b:
        CT_OUTPUT_1.append(a)
    else:
        CT_OUTPUT_1.append(b)
""",
                ],
            ),
            level(
                "Pass or fail",
                "Test: exam marks arrive (0 to 10). Write \"pass\" for 5 or more, \"fail\" otherwise.",
                [[7, 4, 5, 9, 2, 5, 10]],
                """
while len(CT_INPUT_1) > 0:
    mark = CT_INPUT_1.pop(0)
    if mark >= 5:
        CT_OUTPUT_1.append("pass")
    else:
        CT_OUTPUT_1.append("fail")
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    mark = CT_INPUT_1.pop(0)
    if mark > 5:
        CT_OUTPUT_1.append("pass")
    else:
        CT_OUTPUT_1.append("fail")
""",
                    """
while len(CT_INPUT_1) > 0:
    mark = CT_INPUT_1.pop(0)
    if mark >= 5:
        CT_OUTPUT_1.append("pass")
    CT_OUTPUT_1.append("fail")
""",
                ],
            ),
        ],
    },
    # ---------------------------------------------------------------- EASY (Jordi Garcia)
    {
        "owner": "jgarcia",
        "title": "Patterns with repeat",
        "description": "Easy · Repeat blocks: do something a fixed number of times.",
        "difficulty": EASY,
        "students": ["marc.soler", "pol.ferrer", "biel.navarro", "hugo.sanchez", "martina.gil", "eric.molina", "carla.font", "joan.riera", "noa.bosch"],
        "levels": [
            level(
                "A row of stars",
                "Read how many stars are needed, then write that many \"*\".",
                [[6]],
                """
n = CT_INPUT_1.pop(0)
for _ in range(n):
    CT_OUTPUT_1.append("*")
""",
                mistakes=[
                    """
n = CT_INPUT_1.pop(0)
for _ in range(5):
    CT_OUTPUT_1.append("*")
""",
                    """
n = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append("*")
""",
                ],
            ),
            level(
                "Echo, echo, echo",
                "Every value comes back three times in a row.",
                [[2, 8, 5]],
                """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    for _ in range(3):
        CT_OUTPUT_1.append(v)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    for _ in range(3):
        CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
""",
                    """
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    for _ in range(2):
        CT_OUTPUT_1.append(v)
""",
                ],
            ),
            level(
                "Times table",
                "Read a number and write its times table, from 1× to 10×.",
                [[7]],
                """
n = CT_INPUT_1.pop(0)
i = 1
while i <= 10:
    CT_OUTPUT_1.append(n * i)
    i = i + 1
""",
                mistakes=[
                    """
n = CT_INPUT_1.pop(0)
i = 1
while i < 10:
    CT_OUTPUT_1.append(n * i)
    i = i + 1
""",
                    """
n = CT_INPUT_1.pop(0)
i = 0
while i < 10:
    CT_OUTPUT_1.append(n * i)
    i = i + 1
""",
                ],
                distractors=["repeat"],
            ),
            level(
                "Staircase",
                "Test: for each value n, write the steps 1, 2, … up to n.",
                [[3, 1, 4]],
                """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    i = 1
    while i <= n:
        CT_OUTPUT_1.append(i)
        i = i + 1
""",
                mistakes=[
                    """
i = 1
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    while i <= n:
        CT_OUTPUT_1.append(i)
        i = i + 1
""",
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    i = 1
    while i < n:
        CT_OUTPUT_1.append(i)
        i = i + 1
""",
                ],
            ),
        ],
    },
    # ---------------------------------------------------------------- MEDIUM-HARD (Jordi Garcia)
    {
        "owner": "jgarcia",
        "title": "Counting and totals",
        "description": "Medium · Variables that remember: running totals, counters and the biggest value so far.",
        "difficulty": MEDIUM,
        "students": ["marc.soler", "hugo.sanchez", "martina.gil", "eric.molina", "carla.font", "noa.bosch", "adria.pons", "lucia.ortega", "student"],
        "levels": [
            level(
                "Running total",
                "After each value, write the total of everything read so far.",
                [[5, 3, 8, 2, 6]],
                """
total = 0
while len(CT_INPUT_1) > 0:
    total = total + CT_INPUT_1.pop(0)
    CT_OUTPUT_1.append(total)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    total = total + CT_INPUT_1.pop(0)
    CT_OUTPUT_1.append(total)
""",
                    """
while len(CT_INPUT_1) > 0:
    total = 0
    total = total + CT_INPUT_1.pop(0)
    CT_OUTPUT_1.append(total)
""",
                ],
            ),
            level(
                "Count the zeros",
                "Count how many zeros pass by. Write only the final count.",
                [[0, 4, 0, 0, 7, 1, 0, 3]],
                """
count = 0
while len(CT_INPUT_1) > 0:
    if CT_INPUT_1.pop(0) == 0:
        count = count + 1
CT_OUTPUT_1.append(count)
""",
                mistakes=[
                    """
count = 0
while len(CT_INPUT_1) > 0:
    if CT_INPUT_1.pop(0) == 0:
        count = count + 1
    CT_OUTPUT_1.append(count)
""",
                    """
count = 0
while len(CT_INPUT_1) > 0:
    if CT_INPUT_1.pop(0) == 0:
        count = 1
CT_OUTPUT_1.append(count)
""",
                ],
            ),
            level(
                "The biggest one",
                "Write the largest value on the belt. Careful: the values can be negative.",
                [[-8, -3, -12, -5, -4]],
                """
best = CT_INPUT_1.pop(0)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > best:
        best = v
CT_OUTPUT_1.append(best)
""",
                mistakes=[
                    """
best = 0
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > best:
        best = v
CT_OUTPUT_1.append(best)
""",
                    """
best = CT_INPUT_1.pop(0)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v < best:
        best = v
CT_OUTPUT_1.append(best)
""",
                ],
            ),
            level(
                "Class average",
                "Test: write the average of all marks, rounded down (whole division).",
                [[6, 8, 5, 9, 7, 4]],
                """
total = 0
count = 0
while len(CT_INPUT_1) > 0:
    total = total + CT_INPUT_1.pop(0)
    count = count + 1
CT_OUTPUT_1.append(total // count)
""",
                mistakes=[
                    """
total = 0
count = 0
while len(CT_INPUT_1) > 0:
    total = total + CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(total // count)
""",
                    """
total = 0
while len(CT_INPUT_1) > 0:
    total = total + CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(total // 5)
""",
                ],
            ),
        ],
    },
    # ---------------------------------------------------------------- HARD (Laura Fernández)
    {
        "owner": "lfernandez",
        "title": "Challenge: number puzzles",
        "description": "Hard · Loops inside loops, remainders and careful conditions. Think before you build!",
        "difficulty": HARD,
        "students": ["anna.vidal", "clara.mas", "emma.lopez", "adria.pons", "irene.castro", "max.vila", "oriol.marti", "guillem.sala", "sara.ruiz"],
        "levels": [
            level(
                "Digit sum",
                "For each number, write the sum of its digits (472 → 4 + 7 + 2 = 13).",
                [[472, 15, 9, 1003, 88]],
                """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    s = 0
    while n > 0:
        s = s + n % 10
        n = n // 10
    CT_OUTPUT_1.append(s)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    s = 0
    while n > 0:
        s = s + n % 10
        n = n % 10
    CT_OUTPUT_1.append(s)
""",
                    """
s = 0
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    while n > 0:
        s = s + n % 10
        n = n // 10
    CT_OUTPUT_1.append(s)
""",
                ],
            ),
            level(
                "Fizz buzz belt",
                "Write \"fizzbuzz\" for multiples of 15, \"fizz\" for multiples of 3, \"buzz\" for multiples of 5, and the number otherwise.",
                [[3, 5, 7, 15, 9, 10, 30, 1]],
                """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    if n % 15 == 0:
        CT_OUTPUT_1.append("fizzbuzz")
    elif n % 3 == 0:
        CT_OUTPUT_1.append("fizz")
    elif n % 5 == 0:
        CT_OUTPUT_1.append("buzz")
    else:
        CT_OUTPUT_1.append(n)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    if n % 3 == 0:
        CT_OUTPUT_1.append("fizz")
    elif n % 5 == 0:
        CT_OUTPUT_1.append("buzz")
    elif n % 15 == 0:
        CT_OUTPUT_1.append("fizzbuzz")
    else:
        CT_OUTPUT_1.append(n)
""",
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    if n % 15 == 0:
        CT_OUTPUT_1.append("fizzbuzz")
    if n % 3 == 0:
        CT_OUTPUT_1.append("fizz")
    if n % 5 == 0:
        CT_OUTPUT_1.append("buzz")
""",
                ],
            ),
            level(
                "Collatz steps",
                "From n: if it is even halve it, otherwise do 3n + 1. Count the steps until you reach 1.",
                [[6, 7, 3, 1, 12]],
                """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    steps = 0
    while n != 1:
        if n % 2 == 0:
            n = n // 2
        else:
            n = 3 * n + 1
        steps = steps + 1
    CT_OUTPUT_1.append(steps)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    steps = 0
    while n != 1:
        if n % 2 == 0:
            steps = steps + 1
        else:
            steps = steps + 1
    CT_OUTPUT_1.append(steps)
""",
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    steps = 0
    while n != 1:
        if n % 2 == 0:
            n = n // 2
        else:
            n = 3 * n + 1
    CT_OUTPUT_1.append(steps)
""",
                ],
            ),
            level(
                "Greatest common divisor",
                "Two belts. For each pair, write their greatest common divisor (Euclid: replace (a, b) by (b, a % b) until b is 0).",
                [[12, 35, 18, 100], [8, 21, 27, 75]],
                """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_2.pop(0)
    while b != 0:
        r = a % b
        a = b
        b = r
    CT_OUTPUT_1.append(a)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_2.pop(0)
    while b != 0:
        a = b
        b = a % b
    CT_OUTPUT_1.append(a)
""",
                    """
while len(CT_INPUT_1) > 0:
    a = CT_INPUT_1.pop(0)
    b = CT_INPUT_2.pop(0)
    while b != 0:
        r = a % b
        a = b
        b = r
    CT_OUTPUT_1.append(b)
""",
                ],
            ),
            level(
                "Prime filter",
                "Test: let through only the prime numbers (2, 3, 5, 7, 11, …). 1 is not prime.",
                [[2, 9, 11, 1, 15, 17, 21, 23]],
                """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    if n > 1:
        d = 2
        prime = 1
        while d < n:
            if n % d == 0:
                prime = 0
            d = d + 1
        if prime == 1:
            CT_OUTPUT_1.append(n)
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    d = 2
    prime = 1
    while d <= n:
        if n % d == 0:
            prime = 0
        d = d + 1
    if prime == 1:
        CT_OUTPUT_1.append(n)
""",
                    """
while len(CT_INPUT_1) > 0:
    n = CT_INPUT_1.pop(0)
    d = 2
    prime = 1
    while d < n:
        if n % d == 0:
            prime = 0
        d = d + 1
    if prime == 1:
        CT_OUTPUT_1.append(n)
""",
                ],
            ),
        ],
    },
    # ---------------------------------------------------------------- HARD (Laura Fernández)
    {
        "owner": "lfernandez",
        "title": "Merging conveyors",
        "description": "Hard · Several belts at once and values you must remember between steps.",
        "difficulty": HARD,
        "students": ["emma.lopez", "irene.castro", "adria.pons", "max.vila", "oriol.marti", "guillem.sala", "lucia.ortega", "julia.roca", "nil.camps", "sara.ruiz"],
        "levels": [
            level(
                "Zip the belts",
                "Take one value from each belt in turn: first belt, second belt, first belt, …",
                [[1, 3, 5, 7], [2, 4, 6, 8]],
                """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
    CT_OUTPUT_1.append(CT_INPUT_2.pop(0))
""",
                mistakes=[
                    """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
while len(CT_INPUT_2) > 0:
    CT_OUTPUT_1.append(CT_INPUT_2.pop(0))
""",
                    """
while len(CT_INPUT_1) > 0:
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))
""",
                ],
            ),
            level(
                "No stutter",
                "Remove values that repeat the one right before them (4 4 7 7 7 2 → 4 7 2).",
                [[4, 4, 7, 7, 7, 2, 2, 9, 4]],
                """
prev = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(prev)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v != prev:
        CT_OUTPUT_1.append(v)
    prev = v
""",
                mistakes=[
                    """
prev = CT_INPUT_1.pop(0)
CT_OUTPUT_1.append(prev)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v != prev:
        CT_OUTPUT_1.append(v)
""",
                    """
prev = CT_INPUT_1.pop(0)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v != prev:
        CT_OUTPUT_1.append(v)
    prev = v
""",
                ],
            ),
            level(
                "Pack the runs",
                "Group equal neighbours: write each value on belt 1 and how many times it repeated on belt 2.",
                [[5, 5, 5, 2, 8, 8, 1, 1, 1, 1]],
                """
v = CT_INPUT_1.pop(0)
count = 1
while len(CT_INPUT_1) > 0:
    x = CT_INPUT_1.pop(0)
    if x == v:
        count = count + 1
    else:
        CT_OUTPUT_1.append(v)
        CT_OUTPUT_2.append(count)
        v = x
        count = 1
CT_OUTPUT_1.append(v)
CT_OUTPUT_2.append(count)
""",
                mistakes=[
                    """
v = CT_INPUT_1.pop(0)
count = 1
while len(CT_INPUT_1) > 0:
    x = CT_INPUT_1.pop(0)
    if x == v:
        count = count + 1
    else:
        CT_OUTPUT_1.append(v)
        CT_OUTPUT_2.append(count)
        v = x
        count = 1
""",
                    """
v = CT_INPUT_1.pop(0)
count = 1
while len(CT_INPUT_1) > 0:
    x = CT_INPUT_1.pop(0)
    if x == v:
        count = count + 1
    else:
        CT_OUTPUT_1.append(v)
        CT_OUTPUT_2.append(count)
        v = x
CT_OUTPUT_1.append(v)
CT_OUTPUT_2.append(count)
""",
                ],
            ),
            level(
                "Runner-up",
                "Test: write the second largest value on the belt (all values are different).",
                [[14, 3, 27, 9, 21, 5]],
                """
first = CT_INPUT_1.pop(0)
second = CT_INPUT_1.pop(0)
if second > first:
    t = first
    first = second
    second = t
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > first:
        second = first
        first = v
    elif v > second:
        second = v
CT_OUTPUT_1.append(second)
""",
                mistakes=[
                    """
first = CT_INPUT_1.pop(0)
second = CT_INPUT_1.pop(0)
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > first:
        second = first
        first = v
    elif v > second:
        second = v
CT_OUTPUT_1.append(second)
""",
                    """
first = CT_INPUT_1.pop(0)
second = CT_INPUT_1.pop(0)
if second > first:
    t = first
    first = second
    second = t
while len(CT_INPUT_1) > 0:
    v = CT_INPUT_1.pop(0)
    if v > first:
        first = v
    elif v > second:
        second = v
CT_OUTPUT_1.append(second)
""",
                ],
            ),
        ],
    },
]

# Finished conversations for the help chat: (student, activity title, level name, [(who, text), ...])
HELP_CHATS = [
    ("biel.navarro", "Getting started: moving values", "Add one", [
        ("student", "My program only does the first box and then stops"),
        ("teacher", "Good observation! How many times does your write block run?"),
        ("student", "once"),
        ("teacher", "Right. Which block makes something happen again and again while there are boxes left?"),
        ("student", "repeat while! got it, thanks"),
    ]),
    ("hugo.sanchez", "Counting and totals", "Running total", [
        ("student", "DUM-E says total is not defined but I use it"),
        ("teacher", "You use it, but what is its value the very first time the loop runs?"),
        ("student", "nothing... I need to set it to 0 before the loop"),
        ("teacher", "Exactly. Try it!"),
    ]),
    ("sara.ruiz", "Challenge: number puzzles", "Digit sum", [
        ("student", "it runs forever and DUM-E kicks my block"),
        ("teacher", "Look at the inner loop. What does n become after one turn?"),
        ("student", "n % 10, so it never gets smaller"),
        ("teacher", "That's the problem. What operation removes the last digit instead?"),
        ("student", "n // 10. It works now!"),
    ]),
]

# Students who are waiting for their teacher right now: (student, activity title, level name)
HELP_PENDING = [
    ("pol.ferrer", "Getting started: moving values", "Triple it"),
]
