// AHOX.exe: program ini + file zip yang ditempel di belakangnya (lihat build.sh).
// Pertama kali dibuka: ekstrak ke %LOCALAPPDATA%\AHOX. Lalu jalankan server lokal dan buka jendela aplikasi.
package main

import (
	"archive/zip"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"
)

var build = "dev" // diisi build.sh; berubah = ekstrak ulang

const port = 48763

func main() {
	if err := run(); err != nil {
		fmt.Println("\n\nMaaf, AHOX gagal dibuka:", err)
		fmt.Println("Foto jendela ini dan kirim ke orang yang memberimu aplikasi ini.")
		fmt.Println("Tekan Enter untuk keluar.")
		fmt.Scanln()
		os.Exit(1)
	}
}

func run() error {
	base, err := os.UserCacheDir() // %LOCALAPPDATA%: bisa ditulis tanpa izin admin
	if err != nil {
		return err
	}
	dir := filepath.Join(base, "AHOX")
	url := fmt.Sprintf("http://127.0.0.1:%d", port)
	if healthy(url) { // sudah terbuka: tampilkan jendelanya saja
		return openWindow(dir, url).Start()
	}

	fmt.Println("AHOX - Anti Hoax")
	stamp := filepath.Join(dir, "build.txt")
	if old, _ := os.ReadFile(stamp); string(old) != build {
		if err := extract(dir); err != nil {
			return err
		}
		if err := os.WriteFile(stamp, []byte(build), 0o644); err != nil {
			return err
		}
	}

	fmt.Print("Membuka aplikasi, tunggu sebentar...")
	l, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil { // port dipakai program lain
		if l, err = net.Listen("tcp", "127.0.0.1:0"); err != nil {
			return err
		}
	}
	url = "http://" + l.Addr().String()
	_, p, _ := net.SplitHostPort(l.Addr().String())
	l.Close()

	// Server tersambung ke sini; saat program ini berakhir sambungan putus dan server ikut berhenti.
	alive, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	defer alive.Close()
	go func() {
		if c, err := alive.Accept(); err == nil {
			defer c.Close()
			select {} // tahan sambungan
		}
	}()
	_, alivePort, _ := net.SplitHostPort(alive.Addr().String())

	logPath := filepath.Join(dir, "log.txt")
	log, err := os.Create(logPath)
	if err != nil {
		return err
	}
	python := filepath.Join(dir, "python")
	server := exec.Command(filepath.Join(python, "python.exe"), "-X", "utf8", filepath.Join(dir, "app", "serve.py"), p, alivePort)
	server.Dir = filepath.Join(dir, "app")
	server.Env = append(os.Environ(), "PATH="+python+";"+os.Getenv("PATH")) // ffmpeg.exe ada di folder python
	server.Stdout, server.Stderr = log, log
	server.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000} // CREATE_NO_WINDOW, ikut berlaku untuk ffmpeg
	if err := server.Start(); err != nil {
		return err
	}
	stopped := make(chan error, 1)
	go func() { stopped <- server.Wait() }()
	for start := time.Now(); !healthy(url); {
		select {
		case <-stopped:
			return errors.New("server berhenti, lihat " + logPath)
		case <-time.After(300 * time.Millisecond):
		}
		if time.Since(start) > 3*time.Minute {
			return errors.New("server tidak merespons, lihat " + logPath)
		}
		fmt.Print(".")
	}

	window := openWindow(dir, url)
	if err := window.Start(); err != nil {
		return err
	}
	closed := make(chan error, 1)
	go func() { closed <- window.Wait() }()
	select {
	case <-closed: // browser bawaan: tidak bisa tahu kapan jendelanya ditutup
		fmt.Println("\n\nAHOX terbuka di browser. Biarkan jendela ini terbuka selama memakai AHOX.")
		fmt.Println("Tutup jendela ini untuk keluar.")
		<-stopped
	case <-time.After(5 * time.Second):
		syscall.NewLazyDLL("kernel32.dll").NewProc("FreeConsole").Call() // sembunyikan jendela hitam
		<-closed
	}
	return nil
}

func healthy(url string) bool {
	c := http.Client{Timeout: 2 * time.Second}
	r, err := c.Get(url + "/_stcore/health")
	if err != nil {
		return false
	}
	r.Body.Close()
	return r.StatusCode == 200
}

// openWindow memakai Edge/Chrome dalam mode aplikasi (tanpa bilah alamat); kalau tidak ada, browser bawaan.
func openWindow(dir, url string) *exec.Cmd {
	for _, env := range []string{"ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"} {
		for _, exe := range []string{`Microsoft\Edge\Application\msedge.exe`, `Google\Chrome\Application\chrome.exe`} {
			p := filepath.Join(os.Getenv(env), exe)
			if _, err := os.Stat(p); os.Getenv(env) != "" && err == nil {
				return exec.Command(p, "--app="+url, "--user-data-dir="+filepath.Join(dir, "window"),
					"--no-first-run", "--no-default-browser-check", "--window-size=1000,850")
			}
		}
	}
	return exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
}

func extract(dir string) error {
	self, err := os.Executable()
	if err != nil {
		return err
	}
	z, err := zip.OpenReader(self)
	if err != nil {
		return fmt.Errorf("file AHOX.exe tidak lengkap, unduh ulang (%w)", err)
	}
	defer z.Close()
	if err := os.RemoveAll(filepath.Join(dir, "python")); err != nil { // sisa versi lama
		return err
	}
	var total, done uint64
	for _, f := range z.File {
		total += f.UncompressedSize64
	}
	for _, f := range z.File {
		out := filepath.Join(dir, filepath.FromSlash(f.Name))
		done += f.UncompressedSize64
		if f.FileInfo().IsDir() {
			if err := os.MkdirAll(out, 0o755); err != nil {
				return err
			}
			continue
		}
		if f.Name == "app/registry/public_keys.json" {
			if _, err := os.Stat(out); err == nil {
				continue // versi baru tidak boleh menghapus kunci yang sudah dibuat di laptop ini
			}
		}
		if err := extractFile(f, out); err != nil {
			return err
		}
		fmt.Printf("\rMenyiapkan AHOX (hanya sekali, bisa beberapa menit): %d%% ", done*100/total)
	}
	fmt.Println()
	return nil
}

func extractFile(f *zip.File, out string) error {
	if err := os.MkdirAll(filepath.Dir(out), 0o755); err != nil {
		return err
	}
	r, err := f.Open()
	if err != nil {
		return err
	}
	defer r.Close()
	w, err := os.Create(out)
	if err != nil {
		return err
	}
	if _, err := io.Copy(w, r); err != nil {
		w.Close()
		return err
	}
	return w.Close()
}
