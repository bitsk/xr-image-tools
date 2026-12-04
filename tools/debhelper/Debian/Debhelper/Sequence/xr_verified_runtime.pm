# SPDX-License-Identifier: GPL-3.0-or-later
use strict;
use warnings;
use Debian::Debhelper::Dh_Lib;

insert_after('dh_install', 'dh_xr_verified_runtime');

1;
