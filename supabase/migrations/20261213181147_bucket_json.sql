-- Phase 3: the bucket also holds music_pool.json and entries/<date>/assets.json.
update storage.buckets
set allowed_mime_types = array['audio/mpeg', 'audio/wav', 'audio/x-wav', 'video/mp4', 'text/plain',
                               'application/json']
where id = 'shorts';
