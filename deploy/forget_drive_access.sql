-- After an older database is restored: members connect Google Drive again before their photos show. Access they had
-- ended since that copy was made must not come back with it. The photos themselves are untouched in their Drive.
DO $$ BEGIN
  IF to_regclass('photos_driveconnection') IS NOT NULL THEN
    UPDATE photos_driveconnection SET key = gen_random_uuid(), refresh_token = '', access_token = '', expires_at = NULL;
  END IF;
END $$;
