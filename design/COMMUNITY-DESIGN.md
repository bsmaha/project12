# Community design (#87)

Approved brief: [#87](https://github.com/bsmaha/project12/issues/87). The engine is C's [#88](https://github.com/bsmaha/project12/pull/88), and it stays **off** (`P12_COMMUNITY`). This design changes only templates and CSS, so it can be merged into #88's branch.

Pictures are in `pictures/community/`, made from the real pages with made-up people (`community_capture.py`).

## What changed
- **Way in.** A Community row on Today, under the feature tiles, appears only when the community is open to this member. It shows a count of new replies. There's no fifth tab. Profile → Community stays as it is in #88.
- **Phone.** The top bar has a bell (Replies to you, with a count), sliders (Settings) and, for moderators, a flag (Reports). Categories are a row of chips you can scroll sideways. Search is one field.
- **Desktop (from 900px).** A side menu (New topic, Topics, Replies to you, Settings, Guidelines, then Reports for moderators) replaces the top-bar icons and the tab bar. Forms are a single centred column of 640px.
- **People.** Members show as initials on one of five colours, with no pictures. The join and settings pages preview the initial on each colour. A removed or deleted post shows a neutral placeholder ("Reply removed") with no name and no text. Moderators still see both.
- **Reactions.** Helpful, Well done and Same here, as words with totals. Nobody sees who reacted. On your own posts the totals are plain text, not buttons.
- **Post menu (⋯).**
  - On someone else's post: Report, Hide posts by *name*.
  - On your own post: Edit, Delete (with confirmation).
  - For moderators, a Moderator section: Moderate *name*, then Remove with a reason, or Put it back.
- **Writing.**
  - Categories are chips. A lock note says that only what you type is posted.
  - The Post button stays above the keyboard (see the "With keyboard" picture).
  - Editing explains the "Edited" mark and that moderators keep the reported version.
- **Report.** Reasons are cards, including "Might be under 18". The reporter is told that the author never sees who reported or their note.
- **Leave.** Deleting your posts is the default. You can instead keep them as "Former member", with a warning that the text could still identify you.
- **States.** Every state is in the pictures:
  - read only (home and topic);
  - no access, with "Ask for another look" and "Delete what you wrote";
  - a closed topic;
  - nothing found;
  - long names, titles and text, and a link shown as plain text;
  - switch off: no Today row, and the pages return 404.
- **Moderation.**
  - Each report case shows the reported text, each reason with its note, who reported it and when, and the actions Open in topic, Limit member and "Keep it, close", plus Remove with a reason.
  - The moderation log is folded away, labelled as kept for a year.
  - Limiting a member uses cards for "what" and chips for "how long".

## Needs from the engine (C, #88)
1. Reaction kinds `helpful`, `done`, `same` with the labels Helpful, Well done and Same here, and no emoji (`Reaction.KINDS`).
2. Report reason `underage`, "Might be under 18".
3. `leave` reads `keep=1` to keep posts as "Former member". Deleting stays the default.
4. Notices: in the sample, a removed reply still created a "replied in" notice. That's the visibility point MA raised in the #88 review.
