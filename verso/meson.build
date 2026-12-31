conf = configuration_data()
conf.set('PYTHON', py.full_path())
conf.set('VERSION', meson.project_version())
conf.set('pkgdatadir', pkgdatadir)
conf.set('localedir', localedir)

configure_file(
  input: 'verso.in',
  output: 'verso',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

install_data(
  '__init__.py',
  '__main__.py',
  'app.py',
  'compat.py',
  'completion.py',
  'defaultapp.py',
  'editorconfig.py',
  'emoji.py',
  'filecheck.py',
  'focus.py',
  'folder.py',
  'folderpanel.py',
  'fonts.py',
  'history.py',
  'historydialog.py',
  'html2md.py',
  'links.py',
  'md.py',
  'mdedit.py',
  'outline.py',
  'palette.py',
  'pdfpages.py',
  'preferences.py',
  'render.py',
  'session.py',
  'settings.py',
  'shortcuts.py',
  'spellcheck.py',
  'statusbar.py',
  'steady.py',
  'tables.py',
  'window.py',
  'worker.py',
  install_dir: moduledir,
)

install_data(
  'document/__init__.py',
  'document/clipboard.py',
  'document/core.py',
  'document/editing.py',
  'document/focusmode.py',
  'document/preview.py',
  'document/printing.py',
  'document/search.py',
  'document/spelling.py',
  'document/table_editing.py',
  'document/vim.py',
  install_dir: moduledir / 'document',
)

install_data(
  'data/preview.css',
  'data/preview.js',
  install_dir: moduledir / 'data',
)

install_data(
  'data/snippets/verso.snippets',
  install_dir: moduledir / 'data' / 'snippets',
)

install_subdir(
  'data/vendor',
  install_dir: moduledir / 'data',
)

meson.add_install_script(py, meson.project_source_root() / 'tools' / 'compile_installed.py', moduledir)

# Every module in verso/ and every file in verso/data/ (outside vendor/) has to be in the lists above; a missing one breaks only the installed app.
test(
  'install-list-complete',
  py,
  args: [meson.project_source_root() / 'tools' / 'check_install_list.py', meson.current_source_dir()],
)
