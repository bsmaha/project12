# Community ([#87](https://github.com/bsmaha/project12/issues/87))
Code: `community/`. One shared community for everybody with an account: topics, replies, reactions, search, notices and moderation. Server switch `P12_COMMUNITY`, **off by default**. With it off no page, email or home page mentions it.

The pages are made from the app's own parts. Their design is `design/COMMUNITY-DESIGN.md`.

## Rules
- **Joining is a choice.** Nobody reads or writes before they pick a name, say that they are 18 or older and agree to the guidelines. A new version of the guidelines (`services.GUIDELINES`) asks everybody again.
- **18 or older** is what the member says themselves, not a check. When and for which version of the guidelines is kept (`Member.adult_at`, `guidelines`). Somebody who chose "Under 18" in the questions for their own program can't join or go on. That answer is the only thing read there, and it isn't copied.
- **Others see the chosen name, a color with its first letter, and what the member typed.** Never the email, the account name, workouts, health, meals, photos, alcohol or anything else. No code here reads those. There are no profiles, member lists, uploads, private messages or live chat. A picture isn't offered, because Project12 keeps no members' photos on its server.
- **Nothing is posted for anybody.** A milestone is a topic somebody writes.
- **AI gets nothing.** No coach context and no MCP tool contains the community.
- **Text only.** Everything is escaped, and links can't be clicked. Members can write links two days after they joined.
- A post with the member's own account email in it is refused.
- **Changing a post** counts only for the text the page showed (`services.mark_of`): an older page never overwrites a newer text. A post that a moderator removed can't be changed.

## Spaces
A `Space` is one community, with its own members, names, posts, hidden people, reports and moderators. `kinds.py` says who may enter and who moderates. The app has one kind, `members`; another part of an installation can register its own in `AppConfig.ready()` and reuse everything else. It can also add a sentence before joining, a word beside the name of who runs it, names nobody else may take, its own email look, and the addresses where it exists (`only_where`).

Where somebody stands above whoever runs a space (`Kind.above`), a member can report to them directly. Whoever runs the space then sees no report, number or log line about it, and can't undo a removal or a limit from above. `Kind.case` lets somebody see only the topics and reports of one case, and `Kind.announces` says who writes announcements.

Every address names its space. Every page and every write calls `services.enter`, which asks the kind again, so lost access counts from the next click. Whoever can't be somewhere gets a 404. A write reads the space again and locks it, then the member's row, so a form that was already open doesn't get past a closed space or a limit.

## Moderating
Name at least one moderator before the switch goes on. They need no access to Admin:

```
deploy/manage.sh community add name@example.com
deploy/manage.sh community                      # who moderates; superusers always do
deploy/manage.sh community remove name@example.com
```

- **Reports** keep the text as it was. The first open one sends an email to `P12_ADMIN_EMAIL`, without what was written, and while any stays open a reminder comes every week. An email that couldn't be sent is tried again every 15 minutes with `send_reminders`, and the server's log says so.
- Moderators can remove a reply or topic and put it back, pin, close a topic, write announcements, reset a name, warn a member, and limit one: reading only, or no access, for 1, 7 or 30 days or until ended. The member is told the reason and can use the contact form. The rest of the app stays open to them.
- **Nobody decides about themselves.** A moderator never sees, closes or finds a trace of a report about their own posts, also not by removing or deleting the post: the report stays open with its copy of the text. They can't put their own removed post back. Nobody can limit, end a limit of, or rename another moderator or themselves here. So there have to be at least two, or a superuser.
- **Appeals** come through the contact form, which works without the community and without signing in. Somebody else than the moderator who decided looks at one, where there is somebody else: the log says who it was.
- **Somebody under 18**: whoever reports a post can say so. End their access with "Can't open the community", until ended.
- They never see the account behind a name, or whom somebody hides.
- Where somebody runs a space and others stand above them (`Kind.above_name`), whoever runs it can hand a report on. From then on only those above see it.
- Whoever runs a space can be kept from seeing who sent a report (`Kind.names_reporters`). The report page then asks who should read it, or says that only those above will when it's about whoever runs it.
- **Asking those above** (`services.ask`, page `ask/`): where `Kind.above_name` answers, a member asks them about a decision instead of using the contact form, also when they were shut out or lost access. Whoever runs the space isn't told and finds no line in the log. An answer comes as a notice (`services.answer`), and stands in place of the community for who can't come in. Whoever runs the space can ask them to step in.
- **What those above decide** shows to whoever runs the space only as what came of it: a post removed or put back, a topic pinned or closed, a limit while it's in force. Never the reason, a report, whom it was about, a warning, a reset name, or a limit once it ended, not on a member's page, in the log or in their own notices. The member it's about reads the reason. Who did it decides, not only the mark on the line in the log.
- **Looking isn't deciding.** `Kind.acts` is asked again with every decision a moderator makes, and `Kind.case(…, acting=True)` for which posts and reports.
- **Whoever reported something** sees under Settings what became of it: waiting, removed, or it stays. Never why or who decided.
- Each action is logged with who, what and when, without what a member wrote.

## Notices and emails
Writing in a topic follows it; the member can stop that. New replies show as a number on Today, in Profile and in the community. Emails about replies and about announcements are two switches, both off until the member turns them on. They come as one email, once a day at most, through `send_reminders`. It says only how many there are, and its one-click link stops both. Who asks for the text of replies gets that instead, see below.

An announcement has a form of its own. It goes to the top until it's unpinned, and its author chooses whether it counts in the email. They see how many members asked for that email, never who.

When somebody can't come in any more, because their access ended, the space closed or a limit shuts them out, what was new counts as seen and both emails go off. Nothing from before or meanwhile comes later, and they turn emails on again themselves (`services.silence`). A limit does this at once, everything else with the next `send_reminders`, which includes turning the server switch off. A kind that sees changes of access itself (`Kind.watched`) is asked about each member once a day there, and an email is only sent after asking again in any case.

A space that is closed to everybody is no change of anybody's own: old notices count as seen then too, but what each member chose about emails stays for when it opens again (`services._only_closed`).

Somebody who joined a space and can't come in now can get a page that says so, with the way to delete what they wrote (`Kind.closed`). For everybody else it's a 404. Whoever runs a space can add rules of their own as plain text (`Kind.rules`). They show after the app's own and never replace them.

A kind whose spaces somebody runs gives their name and its own words to the pages (`heading`, `runner`, `reads`, `points`, `advice`, `limit_words`, `strip`). Without them the pages are those of the members' community.

## Answering by email
Off until the server has `P12_REPLY_DOMAIN`, `P12_REPLY_API_KEY` and `P12_REPLY_WEBHOOK_SECRET`. Then a member can turn on **Answer by email** under Settings, beside New replies and only together with it. Nobody is moved to that by the switch. Code: `by_mail.py` sends, `inbound.py` receives.

- **The author's yes comes first.** With this on, each member is asked once, with their next post, whether others may get it and their later posts by email (`_share.html`; `Member.sharing` keeps the version of the question and `shared_at` when). Both answers post it. **My posts in emails** under Settings changes it. Each post keeps whether its author had agreed when they wrote it (`Post.mailable`), and nothing sets that later: not agreeing afterwards, not an edit. Taking the yes back, or leaving, clears it on everything they wrote, for good. A post without it is only counted, as before. A topic's title goes along only when its author had agreed too, and an answer by email from somebody who wasn't asked yet isn't sent on.
- **One email for each topic with new replies**, at most 5 a day for each member and `P12_REPLY_EMAILS_A_DAY` (40) for everybody together, because a free plan sends 100 emails a day and sign-up needs them too. What is above that is in the daily number. Right before each one the member's row, account and the topic are locked and everything is asked again: access, membership, the choice, the confirmed address, and that each reply is still there and visible (`by_mail._allow`). Nothing of the text is kept for a later try. An email that is already on its way can't be called back. The subject and the preview name no topic.
- **Two things must be right, and neither is enough alone.** The address the email can be answered to is secret, was sent to one member and counts for one topic and 30 days; the server keeps only a hash. It's bound to the account's address as it was confirmed when the email went out: a changed one ends it, also when it's changed back. All of this is asked again after the email was fetched, under the same locks as the posting (`by_mail.answered`). And the answer must come from that member's own account address, and the receiving server must have found that its domain vouches for it, not the email itself: a DMARC pass, or a DMARC "gray" (no policy, or `p=none` as at Gmail and Outlook) together with a DKIM pass, which Resend gives only when the sender's own domain signed. SPF alone, a fail, no verdict, two senders or another address: it's dropped. So forwarding an email gives nobody the right to answer.
- **The same rules as the page.** `services.reply` posts it, so lost access, a limit, a closed topic, hidden or removed topics, links in the first two days, the account's own address and the limits against floods all count. Under new terms nothing is posted until they are accepted. An email can never start a topic, change one, or react.
- **Only what was written now is posted.** The quoted email, with other people's words, is cut off, and so are common signatures. A signature that looks like ordinary text can't be told apart, so the email asks to look at the answer afterwards. Its author sees “By email” at it, nobody else does. Attachments are never fetched, and an email without plain text isn't posted.
- **Thrown away without a word:** a wrong or old address, a sender that isn't proven, automatic answers, lists, delivery reports, and the same email again. Whoever is proven to be the member reads in an email why an answer wasn't posted (never that they are limited, only to open the topic), at most 3 times a day.
- **It ends at once** when they turn it off, unsubscribe, leave, lose access, change their address or delete their account, and when the space closes. Addresses from before don't come back when they turn it on again. A backup that is restored with all emails off has this off too.
- **What is kept:** no email. Only a hash of its number for 60 days, and the hashes of addresses for 30. Resend keeps its copy for up to 30 days on a free plan. The server's log says why something was dropped, never who or what.
- **For everybody else in the topic:** a reply that was sent to somebody stays in their mailbox when it's changed or deleted later. The guidelines page and Privacy say so while this is on.

To set it up:
1. At [Resend](https://resend.com), make a separate team that does nothing but receive. Emails that arrive count towards the same daily number as those that go out, and anybody can write to the domain. In a team of its own, a flood stops only the answering and never a password reset.
2. There, add the domain `reply.<your domain>` and turn on **Receiving**. Resend shows one MX record.
3. Add exactly that MX record where the domain's DNS is, for the name `reply`. Leave the records of the main domain as they are.
4. In that team, add a webhook to `https://<your address>/hooks/community-mail/` with only the event `email.received`, and copy its signing secret (`whsec_…`). Make an API key that can read received emails.
5. Put the domain, the key and the secret into `project12.env` and restart. Then answer one email yourself, and one from another address: only the first may appear.

## What is kept
| What | How long |
|---|---|
| A post or topic | Until its author deletes it. A topic that others replied in keeps their replies, without its title and text |
| Everything of a member who leaves | Deleted at once, unless they choose to keep their posts as "Former member". Those stay theirs to export and delete under Your data, and carry their new name if they join again. Posts a moderator removed aren't kept. Apart from that only a limit in force, or an open report about them, stays until it ends, so that leaving doesn't undo it |
| Everything of a deleted account | Deleted at once, also posts they had kept there, and reports about them. Replies by others stay |
| A post or topic a moderator removed | 90 days, time enough for an appeal. A topic goes with all its replies |
| Notices | 90 days |
| Closed reports, with their copy of the text | 90 days |
| Open reports, and the posts they are about | Until a moderator closes them, with a reminder every week |
| A limit | While it's in force, and 1 year after it ended |
| The moderators' log | 1 year |

`services.tidy` does this with every `send_reminders`. There is no other exception: keeping something longer, for a safety or legal reason, is the owner's decision, made and written down for that one case, and the app has no switch for it. **The one documented exception (MA, 2026-12-30):** deleting an account is never held up, so it also deletes open reports about that account. Nobody is left to act against.

Leaving (Your data → Community) and the export work also with the switch off, after a limit, or when somebody lost access.

Limits against floods: 5 topics a day, 20 replies, 200 reactions and 20 reports an hour for each member.

## Where the code comes from
Written for Project12. The owner's Dogear, ChapterWiz and SalvageFlow have communities; Mostrava has none. Only their approach was reused, no code: a chosen name instead of the account (ChapterWiz), private blocks, reports with a decision, limits with a reason (Dogear and ChapterWiz), flat topics with categories (all three). Those repositories are private and have parts that don't belong here, such as private messages.

## Before it opens
1. The design is approved and built.
2. The owner agrees to the guidelines, the 18+ rule, the times above and the part about the community in the Terms of Use. That part is in the text only while a community is switched on. **Switching it on changes the Terms:** every member is asked to accept it before they next use the app, also those who never join. Switching it off and on again asks nobody who accepted it. The wording is `templates/project12/public/terms_community.html`; a change that matters needs a new version in `community/apps.py`.
3. A moderator is named, and `P12_ADMIN_EMAIL` and the contact form work.

Tests: `tests/test_community.py`, `tests/test_community_mail.py`, `tests/e2e/test_community_browser.py`.
