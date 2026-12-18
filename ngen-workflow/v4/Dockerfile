# Image for building the NWM v4 hydrofabric with NOAA-OWP/hydrofabric.
#
# Separate from ngen-workflow/Dockerfile on purpose: the v2.2 and v2.3
# pipelines depend on hfrefactor / hfaggregate / hfngen and a different
# hfutils, and must stay reproducible.
#
# This image mirrors the environment NOAA-OWP/hydrofabric declares and tests in
# CI (.github/workflows/ci.yml): R 4.4 on Ubuntu, Ubuntu's own GDAL / GEOS /
# PROJ, and mapshaper from npm. Upstream publishes minimums only (no lockfile):
#   GDAL >= 3.5, GEOS >= 3.11, PROJ >= 9, hfutils >= 0.4.3, mapshaper.
# Ubuntu 24.04 (noble) provides GDAL 3.8, GEOS 3.12 and PROJ 9.4. Miniconda is
# deliberately not installed: it would put a second GDAL / GEOS / PROJ ahead of
# the system ones on PATH.
#
# rocker/r-ver:4.4 is R 4.4.3 on Ubuntu 24.04 and is published for amd64 and
# arm64, so this builds for the platform of the machine that builds it. The
# target platform for shared use (amd64 for Linux hosts and CI, or multi-arch)
# is not decided yet. It was built and tested on arm64 only.
FROM rocker/r-ver:4.4

# System libraries listed in upstream's CI, plus the GDAL command-line tools
# (gdalbuildvrt, ogr2ogr) that our pipeline stages call, and git for the
# upstream test sources below.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
    gdal-bin \
    git \
    libcurl4-openssl-dev \
    libgdal-dev \
    libgeos-dev \
    libglpk-dev \
    libnetcdf-dev \
    libproj-dev \
    libsqlite3-dev \
    libssl-dev \
    libudunits2-dev \
    libv8-dev \
    libxml2-dev \
    nodejs \
    npm \
    pkg-config \
    xz-utils \
 && rm -rf /var/lib/apt/lists/*

# mapshaper is used by the aggregate phase.
RUN npm install -g mapshaper

# Fail the build on any R error. install.packages() and remotes::install_github()
# only warn when a package fails to install, so every install below ends with an
# explicit check that the packages are really present.
ENV R_FAIL="options(error=function() quit(status=1));"

# arrow is a Suggests of hydrofabric but is required for the parquet inputs
# (channel table, lake mask). testthat and withr are needed to run its tests.
RUN Rscript -e "$R_FAIL pkgs <- c('remotes', 'arrow', 'testthat', 'withr'); install.packages(pkgs); stopifnot(all(pkgs %in% rownames(installed.packages())))"

# hydrofabric is pinned to a commit of NOAA-OWP/hydrofabric main. Its code is
# identical to tag v0.1.0; the two later commits only change URLs, including its
# `Remotes:` line, which points hfutils at NOAA-OWP/hfutils. hfutils is
# therefore resolved by upstream's own DESCRIPTION, not pinned here. The next
# step records what was resolved so a later build can pin it.
ARG HYDROFABRIC_REF=16c425c8d0f537050e07cfdee7253402eb13bd8a
RUN Rscript -e "$R_FAIL remotes::install_github('NOAA-OWP/hydrofabric@${HYDROFABRIC_REF}'); stopifnot(all(c('hfutils', 'hydrofabric') %in% rownames(installed.packages())))"

# Upstream sources at the same commit, used only to run its test suite:
#   Rscript -e 'testthat::test_dir("tests/testthat", package = "hydrofabric", load_package = "installed")'
RUN git clone https://github.com/NOAA-OWP/hydrofabric.git /opt/hydrofabric-src \
 && git -C /opt/hydrofabric-src checkout ${HYDROFABRIC_REF}

# Record the versions this build resolved, and fail if upstream's stated
# minimums are not met.
RUN echo "GDAL  $(gdal-config --version)" \
 && echo "GEOS  $(geos-config --version)" \
 && echo "PROJ  $(pkg-config --modversion proj)" \
 && echo "node  $(node --version)" \
 && echo "mapshaper $(mapshaper --version)" \
 && Rscript -e "$R_FAIL \
    library(hydrofabric); \
    d <- function(p) { x <- packageDescription(p); \
      sprintf('%-12s %s  (%s %s)', p, x\$Version, x\$RemoteRepo %||% 'CRAN', substr(x\$RemoteSha %||% '', 1, 40)) }; \
    cat(R.version.string, '\n'); \
    for (p in c('hydrofabric', 'hfutils', 'sf', 'terra', 'arrow')) cat(d(p), '\n'); \
    stopifnot(packageVersion('hfutils') >= '0.4.3')" \
 && sh -c 'v=$(gdal-config --version); [ "$(printf "%s\n3.5\n" "$v" | sort -V | head -n1)" = "3.5" ]' \
 && sh -c 'v=$(geos-config --version); [ "$(printf "%s\n3.11\n" "$v" | sort -V | head -n1)" = "3.11" ]' \
 && sh -c 'v=$(pkg-config --modversion proj); [ "$(printf "%s\n9\n" "$v" | sort -V | head -n1)" = "9" ]'

RUN mkdir /ngen-workflow
WORKDIR /ngen-workflow

# Same entrypoint as the v2.2 image so existing `docker compose run` command
# lines (`./bash/script.sh`, `-lc "..."`) work the same way.
ENTRYPOINT [ "sh" ]
