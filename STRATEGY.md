# Strategy: MCL (Meeting Corpus Lookup)

## Vision

<!-- vision: author-approved 2026-12-29 -->

### What is this

MCL, short for Meeting Corpus Lookup, makes it faster for AI agents to find things in a private archive of meetings.
It has one job: efficient lookups.
An agent gets to the right passage quickly, reads as little as possible and can see where the passage came from.
Meeting exports are made for keeping, not for agents to read, so they are long and repetitive.
MCL turns each one into short pieces that keep the speaker and the time.
Those pieces form a small, searchable layer beside the original files, so an agent can ask who decided something, what was promised or when a topic last came up.
Its command is `mcl`.

### It does meetings and nothing else

MCL looks things up in meetings and calls, where it matters who spoke and when.
Podcasts and other published recordings stay out, and so do chat threads and email, even though they also have speakers and times.
MCL does not search notes, documents or reference files.
Most of those are already short, so a general search tool suits them.
A product that covers more than meetings can use MCL for the meetings and another tool for the rest.

### An agent reads a little at a time

One overview lists every meeting and stays short enough to read in one go.
Each meeting has a short card, which lists its decisions, actions, commitments, topics and key quotes separately.
An agent opens the exact words only when it needs them.
On made-up one-hour meetings, a card is about 4% as long as the full export.

### It finds things and changes nothing

MCL reads the original files and never changes, moves or deletes them.
Everything it adds sits in a separate folder, which can be deleted and rebuilt from the originals with the same result.
MCL builds the overview and the cards with fixed rules, not with an AI model.
It may shorten a result to save reading, but it does not reword what the archive says.
The agent that asked writes the answer.
MCL does not judge whether a record is accurate or complete.
Filling gaps and fixing mistakes is left to the jobs that build the archive.

### Every result can be checked

Cite it, or it didn't happen.
Every search result leads back to the exact words, with the speaker and the time.
Each decision, action, commitment and quote on a card carries its own citation too, wherever the export says when it came up.
An agent can also open the words around a citation, to check what was meant.
A saved citation keeps pointing to the same words, even when that delays a search improvement.

### Every agent can look things up

An owner's agents should be able to search the archive from any of the owner's computers.
How they reach it depends on what best balances speed against storage.
Searching from another computer stays off until the owner pairs the two.
All of MCL's work runs on the owner's own computers, and so does any optional search model.
MCL sends no archive content to an outside service.
Every search covers the whole archive, and keeping one client's work apart from another's is left to whoever sets up the agent.

### It writes one published format

Everything MCL writes follows one published format with a version number.
A built-in check confirms that the files follow it.
Any tool can read those files, so MCL works on its own or as part of a larger agent setup.

### Better search has to be shown

A change to search counts as better when it finds the evidence for at least one more of the same test questions and loses none it found before.
It adds no more than 10% to what the agent reads.
The questions are fixed before the comparison and do not change once results are in.
Faster lookups are welcome when they return the same results as before.
A change to the format is tested on the same questions too.
The public test uses made-up calls of 30, 60 and 90 minutes.
It counts the evidence found, how much the agent reads, how many commands it runs and how long the lookups take, next to a search of the raw files.

### It works right after download

The basic tool needs only Python, with nothing else to install.
Search methods that need extra software stay optional, even when they find more.
Output is short and predictable, and it tells the agent which command to run next, so the agent does not have to guess.
When a setting would put the archive at risk, MCL stops and says why before it writes anything.

### Where we are today

As of December 2026, MCL reads meetings exported from Fathom.
An agent can search on the computer that holds the archive.
It can also search from another of the owner's computers over an optional private connection, which keeps no copy of the archive there.
On 12 made-up meetings, MCL finds the evidence for all 24 test questions while reading about 85% less than a search of the raw files.
That test uses search words chosen in advance, not questions as people ask them.
The agreed comparison on a real archive has not run yet, so we do not claim the same gain there.

### Where we're headed

First we compare MCL with a search of the raw files on a real archive, in private, and check the answers agents give as well as what the search finds.
The comparison includes [qmd](https://github.com/tobi/qmd), a free search tool for text files, searching by keyword and by meaning.
If one of its methods proves better by the test above, it can become an optional extra, and the built-in search stays.
The results stay private until the archive's owner approves the exact text to publish.
We prepare a launch only once that comparison shows a gain.
The launch covers the tool, its format, the made-up meetings and the public test, so anyone can repeat that test.

Support for other meeting tools is welcome, even for tools we do not use ourselves.
It writes the same published format and comes with made-up test meetings.

### What stays out

MCL does not search anything other than meetings.
It does not replace the original archive.
It does not write summaries or answers.
It is not a cloud service, a hosted sync service or an online database.
It never publishes archive content on its own, to a shared wiki or anywhere else, and this public repository holds only made-up meetings.

A change aligns when it gets an agent to the right evidence in a meeting faster or with less reading, or finds evidence that was missed, and the result still leads back to the original words.
A change should be resisted when it reaches beyond meetings, alters the original files, rewords what they say, sends archive content to an outside service, loses evidence that was found before, adds more than 10% to what the agent reads, breaks saved citations, leaves a citation out or makes the basic tool harder to start.
