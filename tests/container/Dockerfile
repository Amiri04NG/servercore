ARG DISTRO
FROM ${DISTRO}
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y --no-install-recommends apache2 git python3 openssl ca-certificates iproute2 util-linux procps
COPY cycle.sh /cycle.sh
ENTRYPOINT ["bash","/cycle.sh"]
