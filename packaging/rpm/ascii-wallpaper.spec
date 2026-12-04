%global appid io.github.ascii_wall
%global debug_package %{nil}
%{!?python3_sitelib: %global python3_sitelib %(%{__python3} -c "import sysconfig; print(sysconfig.get_path('purelib'))")}

Name:           ascii-wallpaper
Version:        1.1.1
Release:        1%{?dist}
Summary:        Live colored ASCII wallpaper for Linux
License:        MIT
URL:            https://github.com/DevXcodeCpp/ascii-wallpaper
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/ascii-wallpaper-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.11
Requires:       python3-numpy
Requires:       python3-pillow
Requires:       python3-gobject
Requires:       gtk4
Requires:       ffmpeg

%description
Turns video, images, a camera feed or a built-in demo into an animated
character canvas on the X11 desktop. Includes a GTK4 settings window,
presets, export to video/GIF and a live wallpaper layer.

%prep
%setup -q -n ascii-wallpaper-%{version}

%build

%install
mkdir -p %{buildroot}%{_bindir} \
         %{buildroot}%{python3_sitelib} \
         %{buildroot}%{_datadir}/applications \
         %{buildroot}%{_datadir}/icons/hicolor/scalable/apps \
         %{buildroot}%{_mandir}/man1
cp -r ascii_wall %{buildroot}%{python3_sitelib}/
find %{buildroot}%{python3_sitelib}/ascii_wall -name '__pycache__' \
     -type d -prune -exec rm -rf {} +
install -Dpm 755 packaging/common/ascii-wall %{buildroot}%{_bindir}/ascii-wall
install -Dpm 644 packaging/common/ascii-wall.desktop \
        %{buildroot}%{_datadir}/applications/%{appid}.desktop
install -Dpm 644 assets/ascii-wall.svg \
        %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg

%files
%doc README.md README.ru.md CHANGELOG.md LICENSE
%{_bindir}/ascii-wall
%{python3_sitelib}/ascii_wall
%{_datadir}/applications/%{appid}.desktop
%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg

%changelog
* Thu Dec 03 2026 DevXcodeCpp <devxcodecpp@users.noreply.github.com> - 1.1.1-1
- Preview keeps updating with live wallpaper; settings apply immediately.
* Wed Dec 02 2026 DevXcodeCpp <devxcodecpp@users.noreply.github.com> - 1.1.0-1
- English UI by default, bilingual screenshots and packages.
