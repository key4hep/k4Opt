# k4Opt Studio as a container: Node.js builds the static files, an unprivileged Nginx serves them on
# port 8080 and passes on the published studies. No Node.js, Python or study in the image. From the
# repository's root:
#
#   docker build -t k4opt-studio studio
#   docker run --rm -p 8080:8080 k4opt-studio
#
# STUDIO_PUBLICATION names another publication than k4Opt's own (k4opt publish), by its address.
FROM docker.io/library/node:25-alpine@sha256:bdf2cca6fe3dabd014ea60163eca3f0f7015fbd5c7ee1b0e9ccb4ced6eb02ef4 AS build
WORKDIR /studio
# the packages first, the code last: what changes most often is rebuilt alone
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG REVISION=unknown
ENV STUDIO_REVISION=${REVISION}
RUN npm run build

FROM docker.io/nginxinc/nginx-unprivileged:1.31-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
COPY nginx.conf publication.conf /etc/nginx/
COPY start.sh /start.sh
COPY --from=build /studio/dist /srv/studio

ARG REVISION=unknown
LABEL org.opencontainers.image.title="k4opt-studio" \
      org.opencontainers.image.description="k4Opt Studio: detector optimization studies in the browser" \
      org.opencontainers.image.source="https://github.com/key4hep/k4Opt" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.revision="${REVISION}"

# OpenShift runs it as an arbitrary user of group 0; another runtime as this one. Nginx writes only
# to /tmp, so the rest of the filesystem can be read-only.
USER 101
EXPOSE 8080
# in place of the image's entrypoint, whose scripts edit the configuration where it cannot be written
ENTRYPOINT ["/start.sh"]
CMD []
