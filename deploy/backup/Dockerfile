FROM postgres:16-alpine
RUN apk add --no-cache openssl && mkdir /backups && chown postgres /backups
COPY lib.sh backup.sh restore-test.sh restore.sh loop.sh /scripts/
RUN chmod 755 /scripts/*.sh
USER postgres
VOLUME /backups
CMD ["/scripts/loop.sh"]
