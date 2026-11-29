project(
  'qira-qemu-plugin',
  'c',
  version : '1.4',
  # gnu11: POSIX/GNU extensions (realpath, PATH_MAX) the tracer uses, as the old Makefile had
  default_options : ['c_std=gnu11', 'warning_level=2', 'optimization=2'],
)

# qemu-plugin.h is shipped with the QEMU the plugin loads into (API 7, QEMU 11.1.x). It is not a
# pkg-config package, so point at its directory: the devenv sets QEMU_PLUGIN_INCLUDE, and the
# Docker build passes -Dqemu_plugin_include=/opt/qemu/include.
qemu_plugin_include = get_option('qemu_plugin_include')
if qemu_plugin_include == ''
  qemu_plugin_include = run_command(
    'sh', '-c', 'echo "$QEMU_PLUGIN_INCLUDE"', check : true,
  ).stdout().strip()
endif
if qemu_plugin_include == ''
  error('set -Dqemu_plugin_include=<qemu prefix>/include or the QEMU_PLUGIN_INCLUDE env var')
endif

glib = dependency('glib-2.0')

shared_module(
  'qira',
  'qira.c',
  name_prefix : 'lib',          # libqira.so, as the tracer backends expect
  name_suffix : 'so',
  include_directories : include_directories(qemu_plugin_include),
  dependencies : glib,
  install : true,
  install_dir : get_option('libdir') / 'qira',
)
