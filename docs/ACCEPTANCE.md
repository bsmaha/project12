# Optional features: acceptance
For parent [#25](https://github.com/bsmaha/project12/issues/25). The evidence below comes from local tests with made-up data.

## Evidence
| Issue | Merged | Rules | Tests |
|---|---|---|---|
| [#30](https://github.com/bsmaha/project12/issues/30) Foundation | PR 33, 38 | [WELLNESS.md](WELLNESS.md) | `test_wellness.py`, `e2e/test_wellness_browser.py` |
| [#26](https://github.com/bsmaha/project12/issues/26) Nutrition | PR 36 | [NUTRITION.md](NUTRITION.md) | `test_nutrition.py`, `e2e/test_nutrition_browser.py` |
| [#32](https://github.com/bsmaha/project12/issues/32) Supplements | PR 34 | [WELLNESS.md](WELLNESS.md#supplements-32) | `test_supplements.py`, `e2e/test_supplements_browser.py` |
| [#28](https://github.com/bsmaha/project12/issues/28) Measurements | PR 35 | [MEASUREMENTS.md](MEASUREMENTS.md) | `test_measurements.py`, `e2e/test_measurements_browser.py` |
| [#31](https://github.com/bsmaha/project12/issues/31) Photos | PR 39, then moved to Google Drive | [GOOGLE-DRIVE.md](GOOGLE-DRIVE.md) | `test_photos.py`, `e2e/test_photos_browser.py` |
| [#29](https://github.com/bsmaha/project12/issues/29) Full-body training | PR 37 | [TRAINING-ENGINE.md](TRAINING-ENGINE.md#12-optional-full-body-training-29) | `test_full_body.py`, `e2e/test_full_body_browser.py` |
| [#27](https://github.com/bsmaha/project12/issues/27) Exchange, AI, acceptance | this one | [DATA-EXCHANGE.md](DATA-EXCHANGE.md#optional-features-27), [AI-COACH.md](AI-COACH.md#optional-features-27) | `test_wellness_exchange.py`, `test_feature_ai.py`, `test_acceptance.py`, `e2e/test_acceptance_browser.py` |
| [#59](https://github.com/bsmaha/project12/issues/59) Meal photos | not yet | [NUTRITION.md](NUTRITION.md#meal-photos-59), [MCP.md](MCP.md#meal-photos) | `test_meal_photos.py`, `e2e/test_meal_photos_browser.py` |

`test_acceptance.py` and its browser counterpart cover the features together:
- off for new and existing members, and off again gives the original pages back;
- each feature alone, and all of them;
- the member's own day in four timezones, and on the 23-hour and 25-hour days;
- every address under `/app/` signed out, and another member's entries;
- no private words, tokens or photo ids in logs, reminder emails or the default export, and no caching of private pages;
- workouts unchanged by turning features on, using them, importing or approving a draft;
- account deletion, which leaves no row behind and asks Google to put the photo folder in the trash of the member's Drive, and says so when Google doesn't confirm it;
- every page with everything on, at 320, 412 and 1280 pixels wide.

`deploy/rehearse.sh` runs the update, backup, restore and rollback on a throwaway database, and checks that the update turns nothing on for a member who was there before.

## Where the data goes
| Data | Kept | Leaves the server only when |
|---|---|---|
| Meals, supplements, measurements, screening results | Database, until the member deletes them | The member downloads an export, or turns on that feature's AI switch and then asks the coach or uses a connected app |
| Progress photos and meal photos | Only in the member's own Google Drive. Here: file ids, the Google address and encrypted tokens, until deleted | Between the member's browser and Google. To a connected AI app only with the permission and switch for that kind, through our server, which keeps nothing |
| An uploaded import file | Database, at most about a day | Never |
| AI drafts | Database, with the feature's data | They come from the AI; nothing is sent |
| All of it | Encrypted nightly backups | The operator set up off-machine copies |

## Not covered by local tests
- **A real AI provider or connected app.** All AI tests use a stand-in. The first real call is the owner's own, after deployment.
- **A real Google account.** The tests use a stand-in for Google Drive.
- **A real phone.** Screen sizes are emulated in Chromium.
- **Offline or installed use.** The app has no web app manifest or service worker. It works from a home-screen shortcut, needs a connection, and nothing private is stored for offline use.
- **The server.** Its backups, disk, scheduled jobs and mail need the steps below.

## Owner checklist
**Before deployment**
- [ ] Every step of [Before the first release with encrypted backups](../deploy/DEPLOY.md#before-the-first-release-with-encrypted-backups) is seen to work on the server, including an encrypted backup restored in isolation.
- [ ] `P12_FULL_BODY` is set as the owner decided. No exercise professional has reviewed the exercises, and the app says so.
- [ ] `deploy/rehearse.sh <the deployed commit> <the new commit>` passes.
- [ ] After the first nightly backup, no `predeploy-*.dump` older than 28 days is left in the backup folder ([#40](https://github.com/bsmaha/project12/issues/40)).

**After deployment, before turning anything on**
- [ ] Today, Plan and Progress look as before, and Profile → Optional features shows everything off.
- [ ] A second test account shows the same.

**In your own account, one feature at a time**
- [ ] Turn it on, add something for today and see it on Today and Plan.
- [ ] Mark it done, then undo it.
- [ ] Turn it off: it is gone from Today. Turn it on: it is back.
- [ ] Photos: first the setup and every check in [GOOGLE-DRIVE.md](GOOGLE-DRIVE.md). `P12_PHOTOS` stays `0` until then.
- [ ] Reminders: turn one on, and get one email that names no meal, supplement or value.
- [ ] Export with one feature ticked and look inside the file. Import it again: the preview says there is nothing new.

**AI, only if you want it**
- [ ] AI asks you to agree again, and every optional feature's switch is off.
- [ ] Turn on one switch, ask one question, and check "What the coach will see".
- [ ] Turn the feature off and on again: the AI switch is off.

### Meal photos (#59)
Not tried with a real phone, Google account or AI app yet. Use a plate of anything, nothing private.

*Phone and Drive*
- [ ] After the update, Today and Meals look as before: no camera button until Meal photos is on under Optional features.
- [ ] Turn it on. It says that Nutrition and meal planning is needed if that is off.
- [ ] Tap the camera button on a planned meal, then Camera. The phone's camera opens; the photo shows before it is saved, and can be taken again.
- [ ] Save it. It is in "Project12 meal photos" in Drive, not in the progress photo folder, and its details show no location. The meal still says Planned.
- [ ] Photo of a meal → Snack. A snack is on today at your own local time, still Planned, and the camera page opens. Tap Eaten to record it.
- [ ] Turn on flight mode while saving, turn it off and try again: one file in Drive.
- [ ] Delete one photo: gone from the meal and from Drive. Delete a meal with a photo: both are gone.
- [ ] Turn Meal photos off and on: the photos are hidden, then back. Progress photos work all the time.

- [ ] Add entry → Meal → Add photo: the meal is saved and its camera page opens.

### Home-screen icon and other days (#104)
Checked in a browser, not on a real phone.
- [ ] Android, Chrome: remove the old shortcut, open p12.fit, menu → Add to Home screen. The blue icon with the yellow bar is shown, and it opens Today. A shortcut made before the update keeps its old picture.
- [ ] iPhone, Safari: Share → Add to Home Screen. The same icon and the name Project12.
- [ ] Today → tap the date. The phone's own calendar opens, and choosing a day opens it. The same in the alcohol journal.

*Connected AI*
- [ ] After the update, AI asks you to agree again, and both meal photo switches are off. Until you save, connected apps get nothing.
- [ ] With only Progress photos shared, ask the app for your meal photos: it can't get them.
- [ ] Turn on Meal photos and Draft what you ate, connect the app again with both permissions, and start a new chat.
- [ ] Ask what is on the plate. It sees the picture, calls portions estimates and asks about what it can't see.
- [ ] Ask it to draft the log. Nothing is saved yet. Open the review link, correct one portion and approve: the meal has your version, marked as an estimate.
- [ ] Turn the Meal photos switch off: the same chat can't open another photo.

**If something is wrong:** `deploy/rollback.sh --with-db` goes back to before the update. It loses what was entered since, so read [Update and rollback](../deploy/DEPLOY.md#update-and-rollback) first.
