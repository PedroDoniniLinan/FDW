#!/bin/bash
docker compose down -v || exit 1
docker compose up -d || exit 1

until docker compose exec -T db sh -c 'pg_isready -U "$POSTGRES_USER"'; do
    sleep 1
done

docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dn"'
