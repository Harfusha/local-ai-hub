use std::io;

pub(crate) struct SingleInstance {
    #[cfg(unix)]
    _lock: std::fs::File,
    #[cfg(windows)]
    handle: windows_sys::Win32::Foundation::HANDLE,
}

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
                .open(path)?;
            let metadata = lock.metadata()?;
            if !metadata.is_file() || metadata.uid() != unsafe { libc::geteuid() } {
                return Err(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "instance lock is not owned by this user",
                ));
            }
            let result = unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
            if result == 0 {
                Ok(Some(Self { _lock: lock }))
            } else if io::Error::last_os_error().kind() == io::ErrorKind::WouldBlock {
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
            let name: Vec<u16> = std::ffi::OsStr::new(&format!("Local\\{name}"))
                .encode_wide()
                .chain(Some(0))
                .collect();
            let handle = unsafe { CreateMutexW(std::ptr::null(), 0, name.as_ptr()) };
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            if unsafe { GetLastError() } == ERROR_ALREADY_EXISTS {
                unsafe { windows_sys::Win32::Foundation::CloseHandle(handle) };
                Ok(None)
            } else {
                Ok(Some(Self { handle }))
            }
        }
    }
}

#[cfg(windows)]
impl Drop for SingleInstance {
    fn drop(&mut self) {
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.handle) };
    }
}

#[cfg(test)]
mod tests {
    use super::SingleInstance;

    #[test]
    fn a_second_launch_cannot_acquire_the_same_instance_lock() {
        let name = format!("local-ai-hub-test-{}", std::process::id());
        let first = SingleInstance::acquire(&name).unwrap();
        if first.is_some() {
            assert!(SingleInstance::acquire(&name).unwrap().is_none());
        }
    }
}
