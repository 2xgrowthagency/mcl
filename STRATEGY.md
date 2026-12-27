# Strategy: Neocontext (mcl)

## Vision

<!-- vision: author-approved 2026-12-27 -->

### What is this

Neocontext makes it faster for AI agents to find knowledge and documents in a private archive.
It has one job: efficient lookups.
An agent gets to the right passage quickly, reads as little as possible and can see where the passage came from.
Neocontext starts with meetings, because their exports are long and repetitive.
It builds a small, searchable layer beside the original files, so an agent can ask who decided something, what was promised or when a topic last came up.
Its command and repository are named `mcl`.

### It finds things and changes nothing

Neocontext reads the original files and never changes, moves or deletes them.
Everything it adds sits in a separate folder, which can be deleted and rebuilt from the originals with the same result.
It may shorten a result to save reading, but it does not reword what the archive says.
The agent that asked writes the answer.
Neocontext does not judge whether a record is accurate or complete.
Filling gaps and fixing mistakes is left to the jobs that build the archive.

### Every result can be checked

Every search result leads back to the exact words, with the speaker and the time.
A saved citation keeps pointing to the same words, even when that means a search improvement has to wait for another way.

### Every agent can look things up

An owner's agents should be able to search the archive from any of the owner's computers.
How they reach it depends on what best balances speed against storage.
No archive content goes to an outside service.
Every search covers the whole archive, and keeping one client's work apart from another's is left to whoever sets up the agent.

### Better search has to be shown

A change to search counts as better when it finds the evidence for at least one more of the same test questions and loses none it found before.
It adds no more than 10% to what the agent reads.
The questions are fixed before the comparison and do not change once results are in.
Faster lookups are welcome when they return the same results as before.

### It works right after download

The basic tool needs only Python, with nothing else to install.
Search methods that need extra software stay optional, even when they find more.
Output is short and tells the agent which command to run next.
When a setting would put the archive at risk, Neocontext stops and says why before it writes anything.

### Where we are today

As of December 2026, Neocontext reads meetings exported from Fathom.
Only agents on the computer that holds the archive can search it.
On 12 made-up meetings, it answers all 24 test questions while reading about 85% less than a search of the raw files.
The agreed comparison on a real archive has not run yet, so we do not claim the same gain there.

### Where we're headed

First we compare Neocontext on a real archive, in private, and check the answers agents give as well as what the search finds.
Those results stay private until the archive's owner approves the exact text to publish.
We prepare a launch only once the gain is shown.

Agents on the owner's other computers get a way to search, chosen by comparing the options on speed and storage.

After the first comparison, we plan support for other private archives, such as notes and reference files.
One shared tool serves them all, with settings for each kind.
A new kind of archive arrives with its own test questions and is compared with how people search it today.

Support for other meeting tools is welcome, even for tools we do not use ourselves.
It produces the same output and comes with made-up test meetings.

### What stays out

Neocontext does not replace the original archive.
It does not write summaries or answers.
It is not a cloud service or an online database.
It never publishes archive content on its own, and this public repository holds only made-up meetings.

A change aligns when it gets an agent to the right evidence faster or with less reading, or finds evidence that was missed, and the result still leads back to the original words.
A change should be resisted when it alters the original files, rewords what they say, sends archive content to an outside service, loses evidence that was found before, breaks saved citations or makes the basic tool harder to start.
