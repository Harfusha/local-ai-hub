use std::io;

const RESTORE_REQUEST: &str = "desktop_instance_restore_request";

fn request_restore(ctx: &eframe::egui::Context) {
    ctx.data_mut(|data| data.insert_temp(eframe::egui::Id::unique(RESTORE_REQUEST), true));
    ctx.request_repaint();
}

#[test]
fn restore_is_delivered_once_to_the_app_logic() {
    let ctx = eframe::egui::Context::default();
    assert!(!take_restore_request(&ctx));
    request_restore(&ctx);
    assert!(take_restore_request(&ctx));
    assert!(!take_restore_request(&ctx));
}

pub(super) fn take_restore_request(ctx: &eframe::egui::Context) -> bool {
    ctx.data_mut(|data| {
        data.remove_temp::<bool>(eframe::egui::Id::unique(RESTORE_REQUEST))
            .unwrap_or(false)
    })
}

pub(crate) struct SingleInstance {
    #[cfg(unix)]
    _lock: std::fs::File,
    #[cfg(unix)]
    signal_path: std::path::PathBuf,
    #[cfg(windows)]
    handle: windows_sys::Win32::Foundation::HANDLE,
    #[cfg(windows)]
    restore_event: windows_sys::Win32::Foundation::HANDLE,
}

#[cfg(windows)]
// SAFETY: Win32 kernel handles can be waited on from any thread; this owner moves with the listener.
unsafe impl Send for SingleInstance {}

impl SingleInstance {
    pub(crate) fn acquire(name: &str) -> io::Result<Option<Self>> {
        #[cfg(unix)]
        {
            use std::{
                fs::OpenOptions,
                os::{
                    fd::AsRawFd,
                    unix::fs::{MetadataExt, OpenOptionsExt},
                },
            };
            let path =
                std::env::temp_dir().join(format!("{name}-{}.lock", unsafe { libc::geteuid() }));
            let lock = OpenOptions::new()
                .create(true)
                .read(true)
                .write(true)
                .mode(0o600)
                .custom_flags(libc::O_NOFOLLOW)
                .open(&path)?;
            let metadata = lock.metadata()?;
            if !metadata.is_file() || metadata.uid() != unsafe { libc::geteuid() } {
                return Err(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "instance lock is not owned by this user",
                ));
            }
            let result = unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
            if result == 0 {
                lock.set_len(0)?;
                Ok(Some(Self {
                    _lock: lock,
                    signal_path: path,
                }))
            } else if io::Error::last_os_error().kind() == io::ErrorKind::WouldBlock {
                Self::notify_existing(name)?;
                Ok(None)
            } else {
                Err(io::Error::last_os_error())
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::ffi::OsStrExt;
            use windows_sys::Win32::{
                Foundation::{GetLastError, ERROR_ALREADY_EXISTS},
                System::Threading::CreateMutexW,
            };
            let mutex_name: Vec<u16> = std::ffi::OsStr::new(&format!("Local\\{name}"))
                .encode_wide()
                .chain(Some(0))
                .collect();
            let handle = unsafe { CreateMutexW(std::ptr::null(), 0, mutex_name.as_ptr()) };
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            if unsafe { GetLastError() } == ERROR_ALREADY_EXISTS {
                unsafe { windows_sys::Win32::Foundation::CloseHandle(handle) };
                Self::notify_existing(name)?;
                Ok(None)
            } else {
                let event_name: Vec<u16> = std::ffi::OsStr::new(&format!("Local\\{name}-restore"))
                    .encode_wide()
                    .chain(Some(0))
                    .collect();
                let restore_event = unsafe {
                    windows_sys::Win32::System::Threading::CreateEventW(
                        std::ptr::null(),
                        0,
                        0,
                        event_name.as_ptr(),
                    )
                };
                if restore_event.is_null() {
                    unsafe { windows_sys::Win32::Foundation::CloseHandle(handle) };
                    return Err(io::Error::last_os_error());
                }
                Ok(Some(Self {
                    handle,
                    restore_event,
                }))
            }
        }
    }

    pub(crate) fn notify_existing(name: &str) -> io::Result<()> {
        #[cfg(unix)]
        {
            use std::{
                fs::OpenOptions,
                io::{Seek, SeekFrom, Write},
                os::unix::{fs::MetadataExt, fs::OpenOptionsExt},
            };
            let path =
                std::env::temp_dir().join(format!("{name}-{}.lock", unsafe { libc::geteuid() }));
            let file = OpenOptions::new()
                .write(true)
                .custom_flags(libc::O_NOFOLLOW)
                .open(&path)?;
            let metadata = file.metadata()?;
            if !metadata.is_file() || metadata.uid() != unsafe { libc::geteuid() } {
                return Err(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "instance lock is not owned by this user",
                ));
            }
            let mut file = file;
            file.seek(SeekFrom::Start(0))?;
            file.write_all(&[1])?;
            file.flush()
        }
        #[cfg(windows)]
        {
            use std::os::windows::ffi::OsStrExt;
            use windows_sys::Win32::{
                Foundation::{ERROR_FILE_NOT_FOUND, ERROR_INVALID_HANDLE},
                System::Threading::{OpenEventW, SetEvent, EVENT_MODIFY_STATE},
            };
            let event_name: Vec<u16> = std::ffi::OsStr::new(&format!("Local\\{name}-restore"))
                .encode_wide()
                .chain(Some(0))
                .collect();
            for attempt in 0..5 {
                let event = unsafe { OpenEventW(EVENT_MODIFY_STATE, 0, event_name.as_ptr()) };
                if !event.is_null() {
                    let result = unsafe { SetEvent(event) };
                    unsafe { windows_sys::Win32::Foundation::CloseHandle(event) };
                    return if result == 0 {
                        Err(io::Error::last_os_error())
                    } else {
                        Ok(())
                    };
                }
                let error = io::Error::last_os_error();
                if !matches!(
                    error.raw_os_error(),
                    Some(code)
                        if code == ERROR_FILE_NOT_FOUND as i32
                            || code == ERROR_INVALID_HANDLE as i32
                ) {
                    return Err(error);
                }
                if attempt < 4 {
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
            }
            Err(io::Error::new(
                io::ErrorKind::TimedOut,
                "running desktop instance restore signal unavailable",
            ))
        }
    }

    #[cfg(windows)]
    fn wait_for_restore_event(&self) -> bool {
        (unsafe {
            windows_sys::Win32::System::Threading::WaitForSingleObject(self.restore_event, 250)
        }) == windows_sys::Win32::Foundation::WAIT_OBJECT_0
    }

    pub(crate) fn start_restore_listener(self, ctx: eframe::egui::Context) -> io::Result<()> {
        std::thread::Builder::new()
            .name("local-ai-hub-instance-restore".into())
            .spawn(move || {
                #[cfg(unix)]
                loop {
                    if let Ok(mut signal) = std::fs::File::open(&self.signal_path) {
                        use std::io::Read;
                        let mut byte = [0; 1];
                        if signal.read_exact(&mut byte).is_ok() && byte[0] == 1 {
                            let _ = self._lock.set_len(0);
                            request_restore(&ctx);
                        }
                    }
                    std::thread::sleep(std::time::Duration::from_millis(250));
                }
                #[cfg(windows)]
                loop {
                    if self.wait_for_restore_event() {
                        request_restore(&ctx);
                    }
                }
            })
            .map(|_| ())
    }
}

#[cfg(windows)]
impl Drop for SingleInstance {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.handle);
            windows_sys::Win32::Foundation::CloseHandle(self.restore_event);
        };
    }
}

#[cfg(test)]
mod tests {
    use super::SingleInstance;

    #[test]
    fn a_second_launch_signals_restore_without_acquiring_instance_lock() {
        let name = format!("local-ai-hub-test-restore-{}", std::process::id());
        let first = SingleInstance::acquire(&name).unwrap().unwrap();
        assert!(SingleInstance::acquire(&name).unwrap().is_none());

        #[cfg(unix)]
        assert_eq!(std::fs::read(&first.signal_path).unwrap(), [1]);

        #[cfg(windows)]
        assert_eq!(
            unsafe {
                windows_sys::Win32::System::Threading::WaitForSingleObject(first.restore_event, 0)
            },
            windows_sys::Win32::Foundation::WAIT_OBJECT_0
        );
    }
}
