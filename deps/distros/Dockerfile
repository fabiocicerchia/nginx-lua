# Base images nginx-lua is built on, one per supported distribution.
#
# This file is a version manifest, not a build: nothing runs `docker build` on
# it. Dependabot (docker ecosystem) raises the tags below, and
# bin/generate-supported-versions.py copies them into supported_versions.
#
# Keep it to one `FROM <image>:<tag>` line per distribution. See deps/README.md.

# AlmaLinux is built on almalinux:<release>-<date>. This line follows that
# image's "minimal" twin, published under the same release and date, because
# Dependabot ranks the two as one series when it starts from the plain tag and
# would move the line to "-minimal-" on its first update. Starting from the
# "-minimal-" tag it only considers other "-minimal-" tags, and the generator
# drops the word.
FROM almalinux:10.3-minimal-20261116
FROM alpine:3.24.4
FROM amazonlinux:2023.12.20261120.0
FROM debian:13.8
FROM fedora:45
FROM ubuntu:26.04
