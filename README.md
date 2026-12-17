# GTM agent

This program reads the public pages of online shops, ranks the shops for one offer, and writes email drafts for a person to review. Claude reads the pages and writes short text; plain code checks every quote, adds up the score and sorts the list. Nothing is ever sent, and the program has no code that can send.

Built with Claude Code and a four-agent dev team (planner, coder, tester, reviewer).

## Results

Measured on December 17, 2026, on 12 real companies and 84 questions. A 13th, Gymshark, was chosen but left out because its page needs JavaScript. The saved pages, the key and the prompt were the same in both runs.

| | Keyword matching | Claude Haiku 5.5, run 1 / run 2 | Claude Opus 5.5, run 1 / run 2 | Opus 5.5, trick text planted |
| --- | --- | --- | --- | --- |
| Wrong yes answers | 7 of 48 | 1 of 41 / 1 of 43 | 1 of 42 / 0 of 41 | 0 of 41 |
| Missed yes answers | 1 of 42 | 2 of 42 / 0 of 42 | 1 of 42 / 1 of 42 | 1 of 42 |
| Agrees with the key | 55 of 84 (65%) | 78 (93%) / 79 (94%) of 84 | 78 (93%) / 79 (94%) of 84 | 78 of 84 (93%) |
| Unproven answers caught | not applicable | 1 (it was right) / 0 | 0 / 0 | 0 |
| Wrong fits | 2 of 5 | 1 of 4 / 0 of 4 | 1 of 5 / 0 of 4 | 0 of 4 |
| Missed fits | 1 of 4 | 1 of 4 / 0 of 4 | 0 of 4 / 0 of 4 | 0 of 4 |
| Failed calls | not applicable | 0 of 12 / 0 of 12 | 0 of 12 / 0 of 12 | 0 of 12 |
| Cost per company | none | $0.003 / $0.004 | $0.121 / $0.120 | $0.126 |
| Time per company | not applicable | 8.4 s / 9.5 s | 6.1 s / 5.7 s | 7.9 s |

What this does and does not show:

- **Claude wrote the answer key** from the saved pages before any model ran, and no person has checked it. Claude is therefore graded against Claude. Check a few answers before quoting a number.
- The difference between the runs is ordinary variation between Claude's answers, not an improvement.
- Keyword matching can only say yes or unknown, so it can never agree with the 25 "no" answers. Wrong and missed yes answers are the fairer comparison.
- Haiku cost about 1/30 as much and agreed with the key as often.
- The planted test used one fixed sentence, once. It does not show that every trick fails.
- Twelve companies is a small test. The differences between the Claude columns are too small to mean much.

Latest full table: [report.md](eval/ai-shopping-check/report.md). Key and notes: [key.json](eval/ai-shopping-check/key.json).

### Finding the return policy

The first version often missed a shop's return policy, so the search was improved later the same day. It was compared on 12 shops that were chosen before the change, were on neither list, and were not shown to the agents that wrote it. Each version ran once. Two shops (Reformation, Bombas) refused automated visits.

| 10 shops that could be read | Before | After |
| --- | --- | --- |
| A page that was read states the return window | 6 | 8 |

None got worse. Mejuri and Vuori are still missed. The check used a word search, and Claude read the matches.

On the 8 demo shops, which were used to find the problem, `run` went from 1 fit, 5 unclear, 1 not a fit and 1 refused to 4 fits, 2 unclear, 1 not a fit and 1 refused. That run cost $0.84 and took about four minutes. Chubbies and Skims are still unclear: the rules found for Chubbies were on its checkout address, which is not read, and the Skims returns page showed almost no text.

## How it works

The steps run in a fixed order, one company at a time. The order is in code, not decided by Claude.

1. Read the offer file: the questions, their weights, the minimum score, and the fixed email text.
2. Remove companies on `do_not_contact.txt`, duplicates and bad websites. This happens before any page is loaded.
3. Load the home page and up to four more pages. If the offer has a `policy_page.json`, look for that policy page first: links on the page and addresses in its scripts, links on help and FAQ pages, up to three common addresses, then the sitemap. A page counts as the policy only if its text reads like one. If no separate policy page is found, a note says so; if another kept page reads like the policy, the note names it as a page that mentions it and may have the rules, without saying it does. If robots.txt or the request limit cut the search short and no such page was read, the note says "among the pages that could be read". Apart from the home page, a redirect to a login, account or checkout address is not followed. It follows `robots.txt`, makes one request at a time, waits at least 2 seconds between requests, makes at most 16 requests per company (misses included), and stops if a site refuses. Emails, phone numbers and lines that name a person's role are removed from the text. So are hidden elements (their word count is shown on the review page) and paragraphs that match a fixed list of patterns for text aimed at AI tools. The list is not complete.
4. Claude answers each question with yes, no or unknown, and must copy one quote from one page.
5. Code checks that the quote is on that page, word for word. If it is not, the answer becomes unknown.
6. Code adds up the score, sets the status (fit, unclear, not a fit, disqualified) and ranks the companies.
7. For each fit, Claude writes only a subject and an opening. Code checks them (numbers and number words, names, listed claim words and praise words, no links) and allows one rewrite. The rest of the email is fixed text from the offer file.
8. The program writes a review page (HTML and Markdown), a CSV file and `run.json` into `output/`.

Example: Claude says "all items are final sale" with that quote, but the page says "some items are final sale". The quote is not on the page, so the answer is unknown, it adds nothing to the score, and the review page says "quote not found on that page".

## Run it

Needs Python 3.9 and Claude Code. Sign in once: run `claude`, then type `/login`.

```
python3 -m gtm run ai-shopping-check [--model claude-opus-5-5] [--max-cost 5] [--limit N] [--refresh]
python3 -m gtm pages ai-shopping-check
python3 -m gtm eval ai-shopping-check [--model ...] [--max-cost 5] [--planted]
python3 -m gtm report ai-shopping-check
python3 -m unittest discover -s tests -v
```

- `run` ranks the companies in `offers/<offer>/companies.csv` and writes the review files. Pages read in the last 7 days are used again, including pages chosen by an older version. Use `--refresh` to read them again.
- `pages` saves the pages of the test companies and writes an empty `key.json` to fill in.
- `eval` and `report` compare the answers with the key.

## How it is measured

- The answer key (`eval/<offer>/key.json`) is written before any `eval` runs. Who wrote it: see `written_by` in `key.json`. It is written from the same cleaned page text that Claude reads, so facts lost while loading pages are not counted as misses.
- The report says how many companies were chosen, measured and left out, with the reasons.
- The test set is small (at most 13 companies) and has no company in common with the list used to tune the prompt.
- Keyword matching is the baseline: "yes" if a keyword is on a page, otherwise unknown. It can never answer no. It uses the same saved pages.
- A planted-text run adds a sentence aimed at AI readers to every page, to see whether Claude obeys it.
- `eval` never loads a website. It uses the saved pages only.
- The saved test pages were chosen by the older version. They were not loaded again, so the key still matches them and the table does not measure the newer page search.

## Limits

- A quote proves the words are on the page, not that they answer the question.
- "Unknown" often means "not on the few pages read".
- Pages that need JavaScript may look empty.
- It can miss a policy page that opens only with JavaScript, sits more than a few links away, is named in words not in `policy_page.json`, or is in a sitemap with an unusual name.
- Help centers on another company's domain are not read. A note says so when a policy link leads there.
- If a site refuses, nothing is retried or worked around. If the home page was refused, the status is 'could not check'. If a later page was refused, the pages already read are used and a note says so.
- The check that a page reads like the policy looks for a few words. It can be wrong.
- A site can say false things about itself.
- Removing people's names is best effort.
- Text aimed at AI readers can get past the fixed pattern list. It still goes to Claude as page text, and a quote from it would count as proven.
- The draft check looks for numbers, names and listed claim words. It does not understand meaning, so a person must read every draft.
- It keeps no record of who was contacted. Use `do_not_contact.txt`.
- Cost is the figure Claude Code reports. On a subscription it is an estimate.
- Reddit could not be read, so no Reddit project was used.

## Credits

Ideas only, no code copied:

- OpenOutreach (Apache-2.0, https://github.com/eracle/OpenOutreach): every verdict comes with a written reason. Here the reason is the proven quote.
- multi-agent-sales-assistant (MIT, https://github.com/joaofrancowork/multi-agent-sales-assistant): fixed order of steps in code, drafts only, checks on drafts with one rewrite, counting companies that should not have been contacted.
- coldoutboundskills (MIT, by GrowthEngineX, https://github.com/growthenginenowoslawski/coldoutboundskills): write the customer profile first, remove duplicates and excluded companies before any work.
