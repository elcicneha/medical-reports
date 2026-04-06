# Health Report Manager

I use different labs for different tests. Tracking my results over time was a mess. So I built this to pull everything into one place.


## What it does right now

Upload a lab report PDF → it reads the numbers and shows them in a clean table, with High / Normal / Low labels on each result.

Every upload gets saved, so you can pull up older reports any time.

**Works with:** Tata 1mg, Thyrocare  
**Coming soon:** Orange Health, Redcliffe


## Where this is going

The goal is to see trends over time — not just individual reports. Once the data is in one place, it's a lot easier to ask questions like "has my Vitamin D been consistently low?" or "how have my cholesterol numbers changed over the last year?"

There's also a second use case I want to build towards — making this useful for nutritionists and fitness consultants. They deal with client lab reports all the time but have no good way to track them. The idea is that they could upload their clients' reports here, see trends across visits, and eventually get data-driven suggestions to help build action plans faster. Less manual work, more time actually helping their clients.

More things will get added as needs come up.

---

## How to set it up

```bash
git clone <this-repo>
cd medical-reports

python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

Start the server:
```bash
python server.py
```

Open `http://localhost:8000` → drop in a PDF → done.

---

## Using it from the command line

```bash
python extract.py your-report.pdf -o results/
```

Saves the output to `results/` and it'll show up in the viewer automatically.

---

Needs Python 3.10+. Runs fully locally — nothing goes anywhere.
