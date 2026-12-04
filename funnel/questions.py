"""The questions a brand's ecommerce team might bring to the weekly call. Q1 is the open readout."""

QUESTIONS = [
    {"id": "Q1", "kind": "readout",
     "text": "Find the three leaks in our funnel that cost us the most revenue from November through January, why each might be happening, and what we should test first for each."},
    {"id": "Q2", "kind": "weekly",
     "text": "Conversion fell after Christmas. Is that just the season, or did something in the funnel break?"},
    {"id": "Q3", "kind": "weekly",
     "text": "Which traffic source sends the most shoppers who never look at a product, and is it worth fixing the landing pages they arrive on?"},
    {"id": "Q4", "kind": "weekly",
     "text": "Is checkout working as well on mobile as it does on desktop? If not, where exactly do mobile shoppers fall off?"},
    {"id": "Q5", "kind": "weekly",
     "text": "Do first-time shoppers fall off at a different step than returning ones, and is there anything we can do about it before the next sale?"},
]

SEEDED_QUESTION = ("Do a full audit of our funnel for November through January. File every leak worth at least $50 a week "
                   "that you can find, not just the biggest few, and flag anything that looks like broken tracking.")
