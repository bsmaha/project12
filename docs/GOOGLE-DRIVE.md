# Photos in the member's own Google Drive
Progress photos ([#31](https://github.com/bsmaha/project12/issues/31), [WELLNESS.md](WELLNESS.md#progress-photos)) are saved only in a folder in each member's own Google Drive. A member without a connected Drive can't add photos. Code: `photos/drive.py` and `static/project12/js/photos.js`.

Meal photos ([#59](https://github.com/bsmaha/project12/issues/59), [NUTRITION.md](NUTRITION.md#meal-photos-59)) use the same connection and code, with their own folder, "Project12 meal photos". Everything below goes for both. A member can use either without the other. The connection ends when the last kind is deleted under Your data; deleting one kind while the other is in use only moves its own folder to the trash.

## How it works
- **Photos are never kept on our server,** and pass through it in one case only: an AI app the member allowed to look asks for one ([MCP.md](MCP.md#progress-photos)). Otherwise the browser handles them: it draws a fresh JPEG of at most 1600 px, so location and camera details stay behind, and sends it straight to Google. It reads photos back the same way. The pages need JavaScript.
- **Access is limited to files this app made** (scope `drive.file`). The app can't list or open anything else in the member's Drive.
- **What we store:** Google's id for the account, its email address (shown to the member), the ids of the photo folder and of any it replaced, each photo's file id, view and size, and Google's two access tokens. The tokens are encrypted with `P12_COACH_SECRET` and bound to the member.
- **What the browser gets:** a token that works for about an hour, for that member's files only. Only the pages that show or add photos may contact Google (`core/middleware.py`).
- **Files** are named by day and view as they were when added, such as `2027-01-04 Front.jpg` or `2027-01-04 Meal.jpg`. Correcting the day later doesn't rename the file.
- **Uploading** uses the documented `multipart/related` format. The browser first gets the file id from Google (`files.generateIds`) and keeps it in the tab until our server confirms the photo, so trying again, also after loading the page again or signing in, never makes a second file. Only our server's own `ok` counts as yes. The browser never deletes a file: another tab may be recording it at that moment, or Drive may have been connected again. When our server refuses a photo, the page gives the file's name, so that the member can delete it in the photo folder. If the tab is closed before our server answers, a file can also stay there that isn't shown here.
- **Recording:** before a photo is recorded, the server reads its description from Google (never the picture): it has to be a JPEG, not in the trash, directly in the member's current photo folder, and not used for another photo of either kind or of any member, also when two are recorded at the same moment. For a file that isn't there the answer never tells whether we know its id. Only recorded ids are ever deleted.
- **One Google account belongs to one member here,** also while it is disconnected, because Google gives access per account and app.
- **Changes at the same time:** each connection has a `key` that changes when access begins or ends. A slow answer for an older one changes nothing, and a photo sent with it isn't recorded. The connection is locked while the folder is made, so two first photos share one.
- **Deleting** a photo or check-in deletes the files from Drive first, one by one. While Google doesn't answer, the photo stays listed, so it can be tried again; the page says how many of a check-in are gone. Google's 404 means that the file doesn't exist *or* that this app may no longer see it ([errors](https://developers.google.com/workspace/drive/api/guides/handle-errors)), so then our record goes, and the page says that the file may still be in the photo folder. The same goes for the folder. If Drive isn't connected, only our record goes, and the page says so.
- **Deleting the account, or all photos under Your data,** deletes our data at once, then asks Google to move the folder (and any it replaced) to the trash of the member's Drive, where they have 30 days to take it back, and to end our access. That part can fail, or isn't possible while Drive is disconnected: the page then says what is left and links to the Google Account page. Photos the member moved to another folder stay.
- **Disconnecting** ends our access and keeps the photos. It counts only once Google confirms it; until then the page says that Drive is still connected. Connecting the same account shows the photos again. Another account is refused while there are photos, and access given to it is ended again.
- **Restoring an older database** forgets every member's access (`deploy/forget_drive_access.sql`), so that access someone ended since then doesn't come back. Members connect again.

## Cost
None, as long as the project stays on Google's defaults (checked 2026-12-28).
- The Drive API's Standard Tier is free and slows an app down past its limits instead of billing it ([usage limits](https://developers.google.com/drive/api/guides/limits)). **Never enroll the project in the Scaled Tier**, and don't attach a billing account.
- `drive.file` is a non-sensitive scope, so there is no paid security assessment ([scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)).
- Photos use the member's own Google storage.

## Set up the Google project (once, by the owner)
1. In the [Google Cloud console](https://console.cloud.google.com/), create a project named Project12. Skip billing.
2. Under APIs & Services → Library, enable **Google Drive API**.
3. Open Google Auth Platform and fill in the app name, your support email, and audience **External**.
4. Under Branding, enter the home page (`https://<your site>/`), the privacy page (`https://<your site>/privacy/`), the terms (`https://<your site>/terms/`) and the authorized domain. Google doesn't let you publish without them. Leave the logo empty.
5. Under Data Access, add only `https://www.googleapis.com/auth/drive.file`.
6. Under Clients, create an OAuth client of type **Web application** with this redirect URI, exactly: `https://<your site>/app/photos/drive/callback/`.
7. Under Audience, press **Publish app**. While the app is in "Testing", Google ends each member's connection after 7 days.
8. Put the client id and secret in `project12.env` on the server, never in chat or Git:

```
P12_GOOGLE_CLIENT_ID=
P12_GOOGLE_CLIENT_SECRET=
P12_COACH_SECRET=          # already set if the AI Coach is; see AI-COACH.md
P12_PHOTOS=1
```

After the release that contains this feature is live, press **Verify branding** under Branding, so the consent page shows the app's name. It is free. Google first wants the domain verified in [Search Console](https://search.google.com/search-console) by an owner or editor of this project, and a public privacy page that explains the use of Google Drive.

Photos stay off until all four are set. `P12_PUBLIC_BASE_URL` has to be the address in step 6. If `P12_COACH_SECRET` changes, members have to connect again.

## Check with a real account before turning it on for members
The tests use a stand-in for Google (`tests/fake_drive.py`). These need the real one, with a made-up picture:
- [ ] Connect on a phone. Google's page asks only for files used with this app.
- [ ] Add a photo (this proves the upload format). It appears in the "Project12 progress photos" folder, and its details show no location or camera.
- [ ] See it in the journal and in Compare, then delete it. It is gone from Drive.
- [ ] **The most important one:** Google doesn't say whether the app sees its earlier files again after access ended. Do this twice, once with our Disconnect button and once with Drive's own settings (Manage apps → Project12 → Disconnect from Drive):
  1. Disconnect. After our button, the app is also gone from [the Google Account's connections](https://myaccount.google.com/connections).
  2. Connect the same account again and open an earlier photo.
  3. Delete an earlier photo. It is gone from Drive.

  If earlier photos don't come back, keep photos off: "Connect the same account to see them here again" is then wrong and has to change first. The photos themselves are still in Drive.
- [ ] Turn off the network while a photo is being saved, turn it on, and press Try again. There is one file in Drive.
- [ ] Under Your data, delete all progress photographs. The folder is in Drive's trash, and the app is gone from the connections.
- [ ] Remove the app's access in the Google account's own settings, and see that the page asks to connect again.
- [ ] Meal photos: the steps in [ACCEPTANCE.md](ACCEPTANCE.md#meal-photos-59).
- [ ] Come back after 8 days and see that it is still connected.
