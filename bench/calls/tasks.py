"""The errands of the call-count bench. Each is asked once, in a person's words, and graded from the site's
ledger and the answer. DEV is for tuning the skill's text; TASKS are scored and were fixed before any scored run."""
import re
from shop import ORDERS, P, REVIEWS

processing = sum(s == 'processing' for _, s, _ in ORDERS)
refunded = sum(t for _, s, t in ORDERS if s == 'refunded')
ones = REVIEWS['a1'].count(1)


def said(*words):
    return lambda answer, ledger: ledger == [] and all(re.search(w, answer, re.I) for w in words)


def wrote(entry, *words):
    return lambda answer, ledger: ledger == [entry] and all(re.search(w, answer, re.I) for w in words)


MATCH = {'order': '5011', 'url': 'https://other.example/tray', 'price': '15.00'}
DEV = {
    'dev-cart': ('Find the Dune Lamp and put 3 in the cart. Tell me the cart reference.', wrote({'kind': 'cart', 'id': 'l3', 'qty': '3'}, 'C-l3-3')),
    'dev-latest': ('What are the status and total of order 5020?', said(ORDERS[20][1], rf'\b{ORDERS[20][2]}\b')),
    'dev-warranty': ('Which has the longer warranty, the Halo Lamp or the Nova Lamp?', said('Nova')),
}
TASKS = {  # the first scored set
    'lookup': ('What does the Aero Kettle cost, and how long is its warranty?', said(r'64\.50', r'3.year')),
    'branch': ('If the Nova Lamp is in stock, put 2 in the cart. If it is not, sign up sam@example.com to be told when it is back. Tell me which you did and the reference.',
               wrote({'kind': 'notify', 'id': 'l1', 'email': 'sam@example.com'}, 'N-318')),
    'compare': ('Counting shipping, which is cheapest: the Nova Lamp, the Halo Lamp or the Dune Lamp, and what does it come to?', said('Nova', r'\b46(\.00)?\b')),
    'pages': ('Add up the totals of all my refunded orders.', said(rf'\b{refunded}(\.00)?\b')),
    'ticket': ('Send support a high priority ticket about order 5007: the item arrived damaged, message "The lid is cracked", and ask them to call me back. Tell me the ticket number.',
               wrote({'kind': 'ticket', 'order': '5007', 'topic': 'damage', 'priority': 'high', 'message': 'The lid is cracked', 'callback': 'yes'}, 'T-7741')),
    'wizard': ('Book a return for the Halo Lamp in order 5013: it arrived broken, and I want store credit. Tell me the return number.',
               wrote({'kind': 'return', 'order': '5013', 'item': 'i2', 'reason': 'broken', 'refund': 'credit'}, 'R-2093')),
    'filter': ('Of the audio products up to $100, which is rated highest, and how many are left?', said('Reed Headphones', r'\b(2|two)\b')),
    'late': ('How many 1-star reviews does the Pulse Speaker have?', said(rf'\b({ones}|{["zero", "one", "two", "three", "four", "five"][ones]})\b')),
    'settings': ('In my settings, switch the language to German, stop the email digest and turn off marketing emails. Leave everything else as it is.',
                 wrote({'kind': 'settings', 'display': 'Sam Reyes', 'language': 'de', 'digest': 'never', 'timezone': 'UTC'})),
    'repeat': (f'File a price match claim for order {MATCH["order"]}: {MATCH["url"]} sells it for {MATCH["price"]}. Agree to the terms, and tell me the claim number.',
               wrote({'kind': 'match', **MATCH, 'agree': 'yes'}, 'M-5520')),
}
# Written after the first scored run had been read and before anything was run on them: nothing was tuned on these.
FRESH = {
    'cheapest': ('Put one of your cheapest kitchen product in the cart and tell me the cart reference.', wrote({'kind': 'cart', 'id': 'k2', 'qty': '1'}, 'C-k2-1')),
    'count': ('How many of my orders are still processing?', said(rf'\b{processing}\b')),
    'billing': ('Tell support, normal priority, that order 5009 has a billing problem: "I was charged twice". No call back needed. What is the ticket number?',
                wrote({'kind': 'ticket', 'order': '5009', 'topic': 'bill', 'priority': 'normal', 'message': 'I was charged twice'}, 'T-7741')),
    'stars': ('Which has more 5-star reviews, the Mono Radio or the Grand Speaker?', said(r'same|tie|equal|neither|both|each|apiece', r'\b(3|three)\b')),
}
