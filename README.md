# Event photo search API

Local review edition. Run only on a trusted, isolated development network with synthetic inputs. This snapshot omits indexing records, client endpoints, external test scripts and Git history.

## Flow

FastAPI accepts a reference image, InsightFace extracts a 512-dimensional vector and PostgreSQL ranks stored vectors by cosine distance. Each indexed face may reference the same photo. Results are candidates for review. The reference route takes the first detected face.

## Local development

Use Python 3.12 and install requirements.txt. Apply supabase_setup.sql to a new, disposable database. Supply SUPABASE_URL, SUPABASE_KEY and MAX_COSINE_DISTANCE through local environment variables. Choose a distance cutoff strictly between 0 and 2 from labeled test data. Keep .env outside version control. Start uvicorn main:app --host 127.0.0.1 and inspect /docs.

## Release checks

The SQL table and RPC use bigint IDs in this edition. Check compatibility before migrating an existing database. Test 512-dimensional inputs, empty results, false matches, missed matches and batch failure recovery. Batch state is in memory. Before hosting, require authorization for each collection, constrain image retrieval to controlled storage, limit media size and define deletion and retention rules.
