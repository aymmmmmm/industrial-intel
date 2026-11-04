#!/bin/sh
set -eu
/usr/bin/docker exec industrial-intel-https nginx -t
/usr/bin/docker exec industrial-intel-https nginx -s reload
