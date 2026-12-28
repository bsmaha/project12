# Progress photos in the member's own Google Drive
Progress photos ([#31](https://github.com/bsmaha/project12/issues/31), [WELLNESS.md](WELLNESS.md#progress-photos)) are saved only in a folder in each member's own Google Drive. A member without a connected Drive can't add photos. Code: `photos/drive.py` and `static/project12/js/photos.js`.

## How it works
- **Photos never reach our server.** The browser draws a fresh JPEG of at most 1600 px, so location and camera details stay behind, and sends it straight to Google. It reads photos back the same way. The pages need JavaScript.
- **Access is limited to files this app made** (scope `drive.file`). The app can't list or open anything else in the member's Drive.
- **What we store:** Google's id for the account, its email address (shown to the member), the folder id, each photo's file id, view and size, and Google's two access tokens. The tokens are encrypted with `P12_COACH_SECRET` and bound to the member.
- **What the browser gets:** a token that works for about an hour, for that member's files only. Only the photo pages may contact Google (`core/middleware.py`).
- **Files** are named by day and view as they were when added, such as `2027-01-04 Front.jpg`. Correcting the day later doesn't rename the file.
- **Deleting** a photo or check-in deletes the files from Drive first. If Google can't be reached, nothing is deleted. If Drive isn't connected, only our record goes, and the page says so.
- **Deleting the account, or all photos under Your data,** moves the folder to the trash of the member's Drive, where they have 30 days to take it back, and ends our access. If Google can't be reached at that moment, the folder stays in their Drive.
- **Disconnecting** ends our access and keeps the photos. Connecting the same account shows them again. Another account is refused while there are photos.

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
- [ ] Add a photo. It appears in the "Project12 progress photos" folder, and its details show no location or camera.
- [ ] See it in the journal and in Compare, then delete it. It is gone from Drive.
- [ ] Disconnect, connect the same account again, and see that earlier photos still open.
- [ ] Remove the app's access in the Google account's own settings, and see that the page asks to connect again.
- [ ] Come back after 8 days and see that it is still connected.
