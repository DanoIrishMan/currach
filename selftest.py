import os
os.environ.setdefault("CURRACH_DATA", "/tmp/currach-selftest")
import server as s

B = s.BANK
cases = [
    ("music", 0, "dugal", "suggest"), ("music", 0, "brennan", "correct"), ("music", 0, "Mrs. Doyle", "correct"),
    ("history", 1, "haughey", "correct"), ("history", 1, "de valera", "correct"), ("history", 1, "W.T. Cosgrave", "nearmiss"),
    ("history", 0, "pearse", "ambiguous"), ("history", 0, "Pádraig Pearse", "correct"),
    ("culture", 0, "ciarrai", "correct"), ("culture", 0, "kerry", "nearmiss"), ("culture", 0, "Baile Atha Cliath", "correct"),
    ("geo", 5, "neagh", "correct"), ("geo", 5, "Lough Neagh", "correct"), ("geo", 2, "the river shannon", "correct"),
    ("life", 0, "Taytos", "correct"), ("life", 0, "cheese & onion", "nearmiss"), ("life", 1, "98 fm", "correct"),
    ("sport", 2, "tipp", "correct"), ("sport", 3, "pearse park", "correct"), ("sport", 3, "pearse stadium", "correct"),
    ("music", 2, "corr", "ambiguous"), ("general", 0, "pluto", "nearmiss"), ("general", 0, "jupitar", "suggest"),
    ("geo", 4, "inis mor", "correct"), ("general", 5, "Henry IV Part 2", "correct"), ("culture", 2, "a haon", "correct"),
    ("music", 8, "quinn", "ambiguous"), ("history", 4, "St Patrick", "correct"), ("general", 3, "xyzzy", "wrong"),
]
fails = 0
for cat, i, text, want in cases:
    got = B[cat][i].check(text)
    ok = got["status"] == want
    fails += not ok
    print("ok " if ok else "FAIL", cat, i, repr(text), got)

for n in range(1, 15):
    print(n, s.day_date(n), [q.prompt[:28] for q in s.questions_for(n)][:3])
print("fails:", fails)
