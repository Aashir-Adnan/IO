"""Writes seeds_big.yaml: a ~330-record memory for recall-at-scale cases. Deterministic."""
import random
from pathlib import Path

import yaml

R = random.Random(7)
FIRST = "Ada Bram Cleo Davi Elif Femi Gus Hana Ivo Jun Kofi Lena Milo Nadia Omar Pia Quin Rosa Sven Tara Uma Vik Wren Xavi Yara Zane".split()
LAST = "Adler Bose Costa Dahl Egan Fitch Gill Hart Iyer Jain Kerr Lund Mori Nash Ortiz Pike Rahm Sato Tran Voss".split()
MONTHS = "January February March April May June July August September October November December".split()
THINGS = ["umbrella", "tent", "ladder", "passport photos", "spare charger", "sewing kit", "torch", "toolbox", "winter coat",
          "camping stove", "bike lock", "first aid kit", "tax folder", "guitar tuner", "picnic blanket", "extension lead",
          "paint rollers", "yoga mat", "suitcase", "board games"]
PLACES = ["the hall cupboard", "the loft", "the garage shelf", "the spare room wardrobe", "the shed", "under the bed",
          "the kitchen drawer", "the car boot", "the blue storage box", "the bottom of the stairs cupboard"]
TASKS = ["Call {p} about the party", "Return {p}'s casserole dish", "Email {p} the photos", "Renew the {t} warranty",
         "Pick up {t} from {p}", "Thank {p} for the lift", "Ask {p} about the rota", "Post {p}'s parcel"]
GROC = "oats rice lentils tomatoes onions garlic basil lemons honey flour butter cheddar carrots celery tofu pasta cumin walnuts figs".split()
BOOKS = ["The Overstory", "Braiding Sweetgrass", "Circe", "Klara and the Sun", "Normal People", "The Dispossessed", "Kindred",
         "Station Eleven", "Educated", "Beloved", "The Remains of the Day", "Middlemarch", "Hyperion", "Persepolis",
         "Gilead", "Disgrace", "Ficciones", "Pnin", "Austerlitz", "Orlando"]

people = []
recs = []
for i in range(40):
    n = f"{FIRST[i % len(FIRST)]} {LAST[(i * 3) % len(LAST)]}"
    if any(p["name"] == n for p in people):
        n = f"{FIRST[(i + 5) % len(FIRST)]} {LAST[(i * 7 + 1) % len(LAST)]}"
    people.append({"name": n, "aliases": [], "notes": R.choice(["colleague", "friend", "cousin", "neighbour", "gym buddy", "old classmate"])})
    recs.append({"kind": "fact", "domain": "social", "title": f"{n}'s birthday is {R.choice(MONTHS)} {R.randint(1, 28)}", "people": [n]})
    recs.append({"kind": "fact", "domain": "social", "title": f"{n} likes {R.choice(['jazz', 'hiking', 'pottery', 'chess', 'baking', 'cycling'])}", "people": [n]})
names = [p["name"] for p in people]
for i in range(60):
    p, t = R.choice(names), R.choice(THINGS)
    m, d = R.randint(1, 6), R.randint(1, 28)
    done = i % 6 == 0
    recs.append({"kind": "task", "domain": R.choice(["home", "social", "work"]), "title": R.choice(TASKS).format(p=p, t=t),
                 "due": f"2027-{m:02d}-{d:02d}" if not done else f"2026-11-{R.randint(1, 28):02d}", "status": "done" if done else "open"})
for i in range(40):
    p = R.choice(names)
    m, d = R.randint(1, 6), R.randint(1, 28)
    recs.append({"kind": "event", "domain": R.choice(["social", "work", "health"]),
                 "title": R.choice(["Coffee with", "Call with", "Lunch with", "Catch-up with"]) + f" {p}",
                 "occurred": f"2027-{m:02d}-{d:02d}T{R.randint(9, 18):02d}:00:00", "people": [p]})
for t in THINGS:
    recs.append({"kind": "fact", "domain": "home", "title": f"The {t} is in {R.choice(PLACES)}"})
for g in GROC:
    recs.append({"kind": "grocery", "domain": "home", "title": g, "status": "open",
                 "collection": {"name": "Groceries", "noun": "item", "checkable": True}})
for b in BOOKS:
    recs.append({"kind": "to_read", "domain": "leisure", "title": b, "status": "open",
                 "collection": {"name": "Books to read", "noun": "book", "checkable": True}})
# needles (cases ask about these; the filler above never mentions these names)
people += [{"name": "Ottoline Brandt", "aliases": [], "notes": "old friend"}, {"name": "Cassius Obi", "aliases": [], "notes": "mechanic"},
           {"name": "Fergus Doyle", "aliases": [], "notes": "the roofer"}, {"name": "Fergus Dunne", "aliases": [], "notes": "my optician"},
           {"name": "Mariam Qureshi", "aliases": [], "notes": "cousin getting married"}, {"name": "Birdie Castellano", "aliases": [], "notes": "aunt"},
           {"name": "Wendell Rao", "aliases": [], "notes": "lent me a drill"}]
N = lambda *a: a  # noqa: E731
recs += [
    {"kind": "fact", "domain": "social", "title": "Ottoline Brandt's birthday is August 17", "people": ["Ottoline Brandt"]},
    {"kind": "fact", "domain": "health", "title": "Ottoline Brandt is allergic to shellfish", "people": ["Ottoline Brandt"]},
    {"kind": "fact", "domain": "home", "title": "The spare car key is taped under the second shelf of the garage workbench"},
    {"kind": "fact", "domain": "home", "title": "The flat deed is in the green folder in the filing cabinet"},
    {"kind": "fact", "domain": "social", "title": "The Hollis family's anniversary is June 12"},
    {"kind": "fact", "domain": "home", "title": "The cottage wifi details are in the cabinet above the kettle"},
    {"kind": "task", "domain": "home", "title": "Renew the TV licence", "due": "2027-04-03", "status": "open"},
    {"kind": "task", "domain": "home", "title": "Book the chimney sweep", "due": "2027-03-15", "status": "open"},
    {"kind": "event", "domain": "family", "title": "Parent-teacher evening at St Anne's", "occurred": "2027-03-09T18:30:00"},
    {"kind": "fact", "domain": "social", "title": "Cassius Obi's phone number is 555 0187", "people": ["Cassius Obi"]},
    {"kind": "fact", "domain": "home", "title": "The Wexford storage unit is number 214, padlock code 7731"},
    {"kind": "event", "domain": "family", "title": "Mariam Qureshi's wedding", "occurred": "2027-05-22T15:00:00", "people": ["Mariam Qureshi"]},
    {"kind": "fact", "domain": "health", "title": "My blood type is O negative"},
    {"kind": "fact", "domain": "home", "title": "Pickle the dog is due his rabies booster in September 2027"},
    {"kind": "task", "domain": "home", "title": "Return the drill to Wendell Rao", "due": "2027-01-09", "status": "open", "people": ["Wendell Rao"]},
    {"kind": "fact", "domain": "social", "title": "Birdie Castellano prefers tea, not coffee", "people": ["Birdie Castellano"]},
    {"kind": "fact", "domain": "home", "title": "Fergus Doyle fixed the roof leak; his number is 555 0133", "people": ["Fergus Doyle"]},
    {"kind": "fact", "domain": "health", "title": "Fergus Dunne is my optician", "people": ["Fergus Dunne"]},
    {"kind": "fact", "domain": "work", "title": "The Kowalski project code is KX-9921"},
]
out = {"seeds": {"big": {"extends": "base", "people": people, "records": recs}}}
Path(__file__).with_name("seeds_big.yaml").write_text("# generated by gen_big.py (deterministic); do not edit\n" + yaml.safe_dump(out, sort_keys=False, width=200))
print(len(recs), "records,", len(people), "people")
