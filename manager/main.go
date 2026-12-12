//go:build windows

// ColorSpeck Manager — installs and updates the ColorSpeck tools for DaVinci Resolve.
// ColorSpeck · by LAB. x SUNN. (Trithaset Chaimongkol)
//
// Per-user, no admin (the LUT folder may ask once for permission):
//   %APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\ColorSpeck   scripts
//   %APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Color\ColorSpeck     Color-page scripts
//   %PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\LUT\ColorSpeck                  DCTLs
//   %LOCALAPPDATA%\Programs\ColorSpeck\ColorSpeck.exe                                       this app
//
// Everything it installs is embedded in this exe (payload/), so a new release is
// just a new exe: the app downloads it from GitHub Releases and runs it with --update.
package main

import (
	"embed"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"

	webview "github.com/jchv/go-webview2"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

var Version = "0.0.0" // set by build.sh with -ldflags "-X main.Version=..."

const (
	AppName   = "ColorSpeck"
	Publisher = "LAB. x SUNN. (Trithaset Chaimongkol)"
	Repo      = "mutesonix/ColorSpeck"
	UninstKey = `Software\Microsoft\Windows\CurrentVersion\Uninstall\ColorSpeck`
	RunKey    = `Software\Microsoft\Windows\CurrentVersion\Run`
	AssetExe  = "ColorSpeck-Setup.exe"
)

//go:embed all:payload
var payload embed.FS

//go:embed ui.html
var uiHTML string

//go:embed fonts.css
var fontsCSS string

//go:embed sunn.svg
var sunnSVG []byte

//go:embed lab.svg
var labSVG []byte

//go:embed Doto.woff2
var dotoFont []byte

var (
	w         webview.WebView
	appDir    string
	resolveSp string // ...\DaVinci Resolve\Support (per user)
	lutRoot   string // %PROGRAMDATA%\...\Support\LUT
	autoUpd   bool
	checkOnly bool
	uninstall bool
	removed   bool

	relMu  sync.Mutex
	relNow *release
)

type release struct {
	Tag    string `json:"tag"`
	Notes  string `json:"notes"`
	URL    string `json:"url"`
	Page   string `json:"page"`
	Newer  bool   `json:"newer"`
	Error  string `json:"error,omitempty"`
}

func main() {
	var lutTarget string
	for i, a := range os.Args[1:] {
		switch strings.ToLower(a) {
		case "--update":
			autoUpd = true
		case "--check":
			checkOnly = true
		case "--uninstall", "/uninstall":
			uninstall = true
		case "--install-lut": // elevated helper: copy the embedded DCTLs, then exit
			if i+2 < len(os.Args) {
				lutTarget = os.Args[i+2]
			}
		}
	}
	appDir = filepath.Join(os.Getenv("LOCALAPPDATA"), "Programs", "ColorSpeck")
	resolveSp = filepath.Join(os.Getenv("APPDATA"), "Blackmagic Design", "DaVinci Resolve", "Support")
	pd := os.Getenv("PROGRAMDATA")
	if pd == "" {
		pd = `C:\ProgramData`
	}
	lutRoot = filepath.Join(pd, "Blackmagic Design", "DaVinci Resolve", "Support", "LUT")

	if lutTarget != "" {
		if err := replaceTree("payload/LUT/ColorSpeck", lutTarget); err != nil {
			os.Exit(1)
		}
		os.Exit(0)
	}

	// started at Windows sign-in: stay invisible unless there is something new
	if checkOnly {
		r := checkLatest()
		if !r.Newer {
			return
		}
	}

	dataDir := filepath.Join(os.TempDir(), "colorspeck-webview")
	w = webview.NewWithOptions(webview.WebViewOptions{
		Debug: false, AutoFocus: true, DataPath: dataDir,
		WindowOptions: webview.WindowOptions{Title: "ColorSpeck", Width: 860, Height: 560, IconId: 2, Center: true},
	})
	if w == nil {
		msgBox("ColorSpeck needs Microsoft Edge WebView2.\n\nInstall it from:\nhttps://go.microsoft.com/fwlink/p/?LinkId=2124703\n\nthen open ColorSpeck again.")
		return
	}
	darkTitleBar(uintptr(w.Window()))
	w.SetSize(860, 560, webview.HintFixed)

	w.Bind("goInfo", goInfo)
	w.Bind("goCheck", func() *release { return checkLatest() })
	w.Bind("goInstall", func(opts map[string]any) { go doInstall(opts) })
	w.Bind("goSelfUpdate", func() { go doSelfUpdate() })
	w.Bind("goUninstall", func() { go doUninstall() })
	w.Bind("goSetStartup", setStartup)
	w.Bind("goOpenURL", func(u string) { start("rundll32", "url.dll,FileProtocolHandler", u) })
	w.Bind("goOpenFolder", func(which string) {
		p := map[string]string{"scripts": scriptsDir(), "lut": lutDir(), "backup": backupRoot()}[which]
		if p != "" {
			start("explorer.exe", p)
		}
	})
	w.Bind("goClose", func() { w.Terminate() })

	html := strings.Replace(uiHTML, "{{FONT}}", base64.StdEncoding.EncodeToString(dotoFont), 1)
	html = strings.Replace(html, "{{FONTSCSS}}", fontsCSS, 1)
	html = strings.Replace(html, "{{SUNN}}", "data:image/svg+xml;base64,"+base64.StdEncoding.EncodeToString(sunnSVG), 1)
	html = strings.Replace(html, "{{LAB}}", "data:image/svg+xml;base64,"+base64.StdEncoding.EncodeToString(labSVG), 1)
	w.SetHtml(html)
	w.Run()
	w.Destroy()
	os.RemoveAll(dataDir)
	if removed {
		c := exec.Command("cmd.exe")
		c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000,
			CmdLine: `cmd.exe /c ping 127.0.0.1 -n 3 >nul & rmdir /s /q "` + appDir + `"`}
		c.Start()
	}
}

// ---------------- paths ----------------
func scriptsDir() string { return filepath.Join(resolveSp, "Fusion", "Scripts", "Utility", "ColorSpeck") }
func colorDir() string   { return filepath.Join(resolveSp, "Fusion", "Scripts", "Color", "ColorSpeck") }
func lutDir() string     { return filepath.Join(lutRoot, "ColorSpeck") }
func backupRoot() string { return filepath.Join(os.Getenv("APPDATA"), "ColorSpeck", "backup") }
func stampFile() string  { return filepath.Join(scriptsDir(), "colorspeck.json") }

// files from before ColorSpeck that lived loose in Scripts\Utility and Scripts\Color
var oldCopies = []string{
	`Utility\Batch_Start_TC.py`, `Utility\Make Episode Bins.py`, `Utility\Auto Balance Pregrade.py`,
	`Utility\conform. FCPXML Import.py`, `Utility\spread. Shot Group & Copy Grade.py`,
	`Utility\SUNN_GrabStills.py`, `Utility\SUNN_Dock.py`,
	`Utility\Apply Grade\Apply Grade - Same Clip Name.py`, `Utility\Apply Grade\Apply Grade - Same File Name.py`,
	`Utility\Apply Grade\Apply Grade - Same Source Media.py`, `Utility\Apply Grade\_ApplyGradeCore.pyinc`,
	`Utility\Timeline Tools\Mark Speed Clips.py`, `Utility\Timeline Tools\Clear Speed Marks.py`,
	`Utility\Timeline Tools\_SpeedCore.pyinc`,
	`Color\Auto_Neutral_PreBalance.py`,
}

func findOldCopies() []string {
	base := filepath.Join(resolveSp, "Fusion", "Scripts")
	var out []string
	for _, rel := range oldCopies {
		if st, err := os.Stat(filepath.Join(base, rel)); err == nil && !st.IsDir() {
			out = append(out, rel)
		}
	}
	return out
}

// ---------------- info ----------------
type stamp struct {
	Version   string `json:"version"`
	Installed string `json:"installed"`
}

func readStamp() stamp {
	var s stamp
	if b, err := os.ReadFile(stampFile()); err == nil {
		json.Unmarshal(b, &s)
	}
	return s
}

func payloadList(dir string) []string {
	var out []string
	fs.WalkDir(payload, dir, func(p string, d fs.DirEntry, err error) error {
		if err == nil && !d.IsDir() {
			name := filepath.Base(p)
			ext := strings.ToLower(filepath.Ext(name))
			if (ext == ".py" || ext == ".lua" || ext == ".dctl") && !strings.HasPrefix(name, "_") {
				out = append(out, strings.TrimSuffix(name, filepath.Ext(name)))
			}
		}
		return nil
	})
	return out
}

func goInfo() map[string]any {
	st := readStamp()
	_, dctlErr := os.Stat(filepath.Join(lutDir(), "ColorSpeck Skin.dctl"))
	return map[string]any{
		"version": Version, "installed": st.Version, "installedAt": st.Installed,
		"scripts": payloadList("payload/Scripts"), "dctls": payloadList("payload/LUT"),
		"scriptsDir": scriptsDir(), "lutDir": lutDir(), "dctlHere": dctlErr == nil,
		"old": findOldCopies(), "resolveOpen": resolveRunning(), "startup": startupOn(),
		"autoUpdate": autoUpd, "uninstall": uninstall, "fromCheck": checkOnly,
	}
}

// ---------------- updates ----------------
func vt(v string) [3]int {
	var o [3]int
	for i, m := range regexp.MustCompile(`\d+`).FindAllString(v, 3) {
		o[i], _ = strconv.Atoi(m)
	}
	return o
}

func newer(a, b string) bool { // a > b
	x, y := vt(a), vt(b)
	for i := 0; i < 3; i++ {
		if x[i] != y[i] {
			return x[i] > y[i]
		}
	}
	return false
}

func checkLatest() *release {
	r := &release{Page: "https://github.com/" + Repo + "/releases/latest"}
	client := &http.Client{Timeout: 12 * time.Second}
	req, _ := http.NewRequest("GET", "https://api.github.com/repos/"+Repo+"/releases/latest", nil)
	req.Header.Set("User-Agent", "ColorSpeck/"+Version)
	req.Header.Set("Accept", "application/vnd.github+json")
	resp, err := client.Do(req)
	if err != nil {
		r.Error = "offline"
		return r
	}
	defer resp.Body.Close()
	if resp.StatusCode == 404 {
		r.Error = "no release yet"
		return r
	}
	if resp.StatusCode != 200 {
		r.Error = fmt.Sprintf("GitHub HTTP %d", resp.StatusCode)
		return r
	}
	var gh struct {
		Tag    string `json:"tag_name"`
		Body   string `json:"body"`
		Assets []struct {
			Name string `json:"name"`
			URL  string `json:"browser_download_url"`
		} `json:"assets"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&gh); err != nil {
		r.Error = err.Error()
		return r
	}
	r.Tag = strings.TrimPrefix(gh.Tag, "v")
	r.Notes = gh.Body
	for _, a := range gh.Assets {
		if strings.EqualFold(a.Name, AssetExe) {
			r.URL = a.URL
		}
	}
	r.Newer = r.URL != "" && newer(r.Tag, Version)
	relMu.Lock()
	relNow = r
	relMu.Unlock()
	return r
}

// downloads the new exe and hands over to it; it installs itself with --update
func doSelfUpdate() {
	relMu.Lock()
	r := relNow
	relMu.Unlock()
	if r == nil || r.URL == "" {
		r = checkLatest()
	}
	if r.URL == "" {
		emit(map[string]any{"t": "selfFail", "error": "no download in the latest release"})
		return
	}
	dst := filepath.Join(os.TempDir(), "ColorSpeck-Setup-"+r.Tag+".exe")
	if err := fetch("self", r.URL, dst); err != nil {
		emit(map[string]any{"t": "selfFail", "error": err.Error()})
		return
	}
	if err := exec.Command(dst, "--update").Start(); err != nil {
		emit(map[string]any{"t": "selfFail", "error": err.Error()})
		return
	}
	time.Sleep(300 * time.Millisecond)
	w.Dispatch(func() { w.Terminate() })
}

// ---------------- events ----------------
func emit(ev map[string]any) {
	b, _ := json.Marshal(ev)
	w.Dispatch(func() { w.Eval("window.ev && window.ev(" + string(b) + ")") })
}
func step(key, state, detail string) {
	emit(map[string]any{"t": "step", "key": key, "state": state, "detail": detail})
}

// ---------------- install ----------------
func doInstall(opts map[string]any) {
	defer func() {
		if r := recover(); r != nil {
			emit(map[string]any{"t": "fail", "error": fmt.Sprint(r)})
		}
	}()
	fail := func(key string, err error) {
		step(key, "error", err.Error())
		emit(map[string]any{"t": "fail", "error": err.Error()})
	}
	cleanOld, _ := opts["cleanOld"].(bool)

	// 1. scripts
	step("scripts", "active", "")
	if err := replaceTree("payload/Scripts/Utility/ColorSpeck", scriptsDir()); err != nil {
		fail("scripts", err)
		return
	}
	if err := replaceTree("payload/Scripts/Color/ColorSpeck", colorDir()); err != nil {
		fail("scripts", err)
		return
	}
	step("scripts", "done", fmt.Sprintf("%d scripts", len(payloadList("payload/Scripts"))))

	// 2. DCTLs (the LUT folder lives in ProgramData; ask for permission only if needed)
	step("dctl", "active", "")
	if err := replaceTree("payload/LUT/ColorSpeck", lutDir()); err != nil {
		step("dctl", "active", "asking Windows for permission")
		if err2 := elevatedLUT(); err2 != nil {
			fail("dctl", fmt.Errorf("can't write %s (%v)", lutDir(), err2))
			return
		}
	}
	step("dctl", "done", fmt.Sprintf("%d DCTL", len(payloadList("payload/LUT"))))

	// 3. old copies from before ColorSpeck
	old := findOldCopies()
	switch {
	case len(old) == 0:
		step("cleanup", "skip", "nothing to move")
	case !cleanOld:
		step("cleanup", "skip", "kept where they are")
	default:
		step("cleanup", "active", "")
		dir, err := moveOld(old)
		if err != nil {
			fail("cleanup", err)
			return
		}
		step("cleanup", "done", fmt.Sprintf("%d files → %s", len(old), filepath.Base(dir)))
	}

	// 4. this app + Apps & features + Start menu
	step("app", "active", "")
	if err := installSelf(); err != nil {
		fail("app", err)
		return
	}
	writeStamp()
	step("app", "done", "")
	emit(map[string]any{"t": "installed", "resolveOpen": resolveRunning()})
}

func writeStamp() {
	b, _ := json.MarshalIndent(stamp{Version: Version, Installed: time.Now().Format("2006-01-02 15:04")}, "", "  ")
	os.WriteFile(stampFile(), b, 0o644)
}

// replaceTree copies an embedded folder over dst; files ColorSpeck no longer ships are removed
// (the stamp and Python caches are left alone).
func replaceTree(src, dst string) error {
	if err := os.MkdirAll(dst, 0o755); err != nil {
		return err
	}
	keep := map[string]bool{}
	err := fs.WalkDir(payload, src, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel := strings.TrimPrefix(strings.TrimPrefix(p, src), "/")
		if rel == "" {
			return nil
		}
		out := filepath.Join(dst, filepath.FromSlash(rel))
		if d.IsDir() {
			return os.MkdirAll(out, 0o755)
		}
		b, err := payload.ReadFile(p)
		if err != nil {
			return err
		}
		keep[strings.ToLower(out)] = true
		tmp := out + ".new"
		if err := os.WriteFile(tmp, b, 0o644); err != nil {
			return err
		}
		if err := os.Rename(tmp, out); err != nil {
			os.Remove(tmp)
			return os.WriteFile(out, b, 0o644)
		}
		return nil
	})
	if err != nil {
		return err
	}
	filepath.Walk(dst, func(p string, info os.FileInfo, err error) error {
		if err != nil || info.IsDir() {
			return nil
		}
		n := strings.ToLower(info.Name())
		if n == "colorspeck.json" || strings.HasSuffix(n, ".pyc") {
			return nil
		}
		if !keep[strings.ToLower(p)] {
			os.Remove(p)
		}
		return nil
	})
	return nil
}

func moveOld(list []string) (string, error) {
	base := filepath.Join(resolveSp, "Fusion", "Scripts")
	dir := filepath.Join(backupRoot(), time.Now().Format("2006-01-02_1504"))
	for _, rel := range list {
		src := filepath.Join(base, rel)
		dst := filepath.Join(dir, rel)
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			return dir, err
		}
		if err := os.Rename(src, dst); err != nil {
			b, rerr := os.ReadFile(src)
			if rerr != nil {
				return dir, err
			}
			if werr := os.WriteFile(dst, b, 0o644); werr != nil {
				return dir, werr
			}
			os.Remove(src)
		}
	}
	// empty folders left behind (Apply Grade, Timeline Tools)
	for _, sub := range []string{`Utility\Apply Grade`, `Utility\Timeline Tools`} {
		p := filepath.Join(base, sub)
		if es, err := os.ReadDir(p); err == nil {
			only := true
			for _, e := range es {
				if !(e.IsDir() && e.Name() == "__pycache__") {
					only = false
				}
			}
			if only {
				os.RemoveAll(p)
			}
		}
	}
	return dir, nil
}

func installSelf() error {
	if err := os.MkdirAll(appDir, 0o755); err != nil {
		return err
	}
	self, _ := os.Executable()
	dst := filepath.Join(appDir, "ColorSpeck.exe")
	if !strings.EqualFold(filepath.Clean(self), filepath.Clean(dst)) {
		b, err := os.ReadFile(self)
		if err != nil {
			return err
		}
		if _, err := os.Stat(dst); err == nil {
			old := filepath.Join(appDir, fmt.Sprintf("ColorSpeck.old-%d.exe", time.Now().Unix()))
			if err := os.Remove(dst); err != nil {
				os.Rename(dst, old) // a running exe can be renamed but not deleted
			}
		}
		if err := os.WriteFile(dst, b, 0o755); err != nil {
			return err
		}
	}
	olds, _ := filepath.Glob(filepath.Join(appDir, "ColorSpeck.old-*.exe"))
	for _, o := range olds {
		os.Remove(o)
	}
	k, _, err := registry.CreateKey(registry.CURRENT_USER, UninstKey, registry.SET_VALUE)
	if err != nil {
		return err
	}
	k.SetStringValue("DisplayName", AppName)
	k.SetStringValue("DisplayVersion", Version)
	k.SetStringValue("Publisher", Publisher)
	k.SetStringValue("DisplayIcon", dst+",0")
	k.SetStringValue("InstallLocation", appDir)
	k.SetStringValue("UninstallString", `"`+dst+`" --uninstall`)
	k.SetDWordValue("NoModify", 1)
	k.SetDWordValue("NoRepair", 1)
	k.Close()
	if startupOn() { // keep the sign-in check pointing at the installed copy
		setStartup(true)
	}
	makeShortcut(dst)
	return nil
}

// Start menu shortcut, via the shell's own COM object (no extra packages)
func makeShortcut(target string) {
	lnk := filepath.Join(os.Getenv("APPDATA"), "Microsoft", "Windows", "Start Menu", "Programs", "ColorSpeck.lnk")
	ps := fmt.Sprintf(`$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.Description='ColorSpeck Manager';$s.Save()`,
		strings.ReplaceAll(lnk, "'", "''"), strings.ReplaceAll(target, "'", "''"), strings.ReplaceAll(appDir, "'", "''"))
	hidden("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps)
}

func startupOn() bool {
	k, err := registry.OpenKey(registry.CURRENT_USER, RunKey, registry.QUERY_VALUE)
	if err != nil {
		return false
	}
	defer k.Close()
	_, _, err = k.GetStringValue("ColorSpeck")
	return err == nil
}

func setStartup(on bool) bool {
	k, _, err := registry.CreateKey(registry.CURRENT_USER, RunKey, registry.SET_VALUE)
	if err != nil {
		return false
	}
	defer k.Close()
	if on {
		return k.SetStringValue("ColorSpeck", `"`+filepath.Join(appDir, "ColorSpeck.exe")+`" --check`) == nil
	}
	k.DeleteValue("ColorSpeck")
	return true
}

// ---------------- uninstall ----------------
func doUninstall() {
	os.RemoveAll(scriptsDir())
	os.RemoveAll(colorDir())
	if err := os.RemoveAll(lutDir()); err != nil {
		elevatedRemove(lutDir())
	}
	setStartup(false)
	registry.DeleteKey(registry.CURRENT_USER, UninstKey)
	os.Remove(filepath.Join(os.Getenv("APPDATA"), "Microsoft", "Windows", "Start Menu", "Programs", "ColorSpeck.lnk"))
	entries, _ := os.ReadDir(appDir)
	self, _ := os.Executable()
	for _, e := range entries {
		p := filepath.Join(appDir, e.Name())
		if !strings.EqualFold(p, self) {
			os.RemoveAll(p)
		}
	}
	removed = strings.HasPrefix(strings.ToLower(self), strings.ToLower(appDir))
	time.Sleep(500 * time.Millisecond)
	emit(map[string]any{"t": "uninstalled"})
}

// ---------------- downloads ----------------
type progressWriter struct {
	key        string
	done, size int64
	last       time.Time
}

func (p *progressWriter) Write(b []byte) (int, error) {
	p.done += int64(len(b))
	if time.Since(p.last) > 90*time.Millisecond {
		p.last = time.Now()
		emit(map[string]any{"t": "progress", "key": p.key, "done": p.done, "total": p.size})
	}
	return len(b), nil
}

func fetch(key, url, dst string) error {
	var last error
	for attempt := 0; attempt < 3; attempt++ {
		if attempt > 0 {
			time.Sleep(time.Second * time.Duration(attempt*2))
		}
		if last = fetchOnce(key, url, dst); last == nil {
			return nil
		}
	}
	return fmt.Errorf("download failed: %v", last)
}

func fetchOnce(key, url, dst string) error {
	client := &http.Client{Timeout: 10 * time.Minute}
	req, _ := http.NewRequest("GET", url, nil)
	req.Header.Set("User-Agent", "ColorSpeck/"+Version)
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	tmp := dst + ".dl"
	f, err := os.Create(tmp)
	if err != nil {
		return err
	}
	pw := &progressWriter{key: key, size: resp.ContentLength}
	_, err = io.Copy(io.MultiWriter(f, pw), resp.Body)
	f.Close()
	if err != nil {
		os.Remove(tmp)
		return err
	}
	os.Remove(dst)
	return os.Rename(tmp, dst)
}

// ---------------- elevation (only for the LUT folder in ProgramData) ----------------
type shellExecuteInfo struct {
	cbSize       uint32
	fMask        uint32
	hwnd         uintptr
	lpVerb       *uint16
	lpFile       *uint16
	lpParameters *uint16
	lpDirectory  *uint16
	nShow        int32
	hInstApp     uintptr
	lpIDList     uintptr
	lpClass      *uint16
	hkeyClass    uintptr
	dwHotKey     uint32
	hIcon        uintptr
	hProcess     windows.Handle
}

var (
	shell32         = windows.NewLazySystemDLL("shell32.dll")
	pShellExecuteEx = shell32.NewProc("ShellExecuteExW")
)

func runElevated(args string) error {
	self, _ := os.Executable()
	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString(self)
	params, _ := windows.UTF16PtrFromString(args)
	var hwnd uintptr
	if w != nil {
		hwnd = uintptr(w.Window())
	}
	sei := shellExecuteInfo{fMask: 0x00000040 /* SEE_MASK_NOCLOSEPROCESS */, hwnd: hwnd, lpVerb: verb, lpFile: file, lpParameters: params, nShow: 0}
	sei.cbSize = uint32(unsafe.Sizeof(sei))
	if r, _, e := pShellExecuteEx.Call(uintptr(unsafe.Pointer(&sei))); r == 0 {
		return fmt.Errorf("permission refused (%v)", e)
	}
	defer windows.CloseHandle(sei.hProcess)
	windows.WaitForSingleObject(sei.hProcess, 120000)
	var code uint32
	windows.GetExitCodeProcess(sei.hProcess, &code)
	if code != 0 {
		return fmt.Errorf("helper exit code %d", code)
	}
	return nil
}

func elevatedLUT() error { return runElevated(`--install-lut "` + lutDir() + `"`) }

func elevatedRemove(dir string) {
	c := `/c rmdir /s /q "` + dir + `"`
	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString("cmd.exe")
	params, _ := windows.UTF16PtrFromString(c)
	sei := shellExecuteInfo{fMask: 0x40, lpVerb: verb, lpFile: file, lpParameters: params, nShow: 0}
	sei.cbSize = uint32(unsafe.Sizeof(sei))
	if r, _, _ := pShellExecuteEx.Call(uintptr(unsafe.Pointer(&sei))); r != 0 {
		windows.WaitForSingleObject(sei.hProcess, 30000)
		windows.CloseHandle(sei.hProcess)
	}
}

// ---------------- helpers ----------------
func resolveRunning() bool {
	out, err := hiddenOutput("tasklist.exe", "/FI", "IMAGENAME eq Resolve.exe", "/NH")
	return err == nil && strings.Contains(strings.ToLower(out), "resolve.exe")
}

func hidden(name string, args ...string) error {
	c := exec.Command(name, args...)
	c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
	return c.Run()
}

func hiddenOutput(name string, args ...string) (string, error) {
	c := exec.Command(name, args...)
	c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
	b, err := c.Output()
	return string(b), err
}

func start(name string, args ...string) error { return exec.Command(name, args...).Start() }

func darkTitleBar(hwnd uintptr) {
	dwm := windows.NewLazySystemDLL("dwmapi.dll")
	set := dwm.NewProc("DwmSetWindowAttribute")
	if set.Find() != nil {
		return
	}
	on := int32(1)
	set.Call(hwnd, 20, uintptr(unsafe.Pointer(&on)), 4)
	black := uint32(0x00000000)
	set.Call(hwnd, 35, uintptr(unsafe.Pointer(&black)), 4)
	white := uint32(0x00F4F4F4)
	set.Call(hwnd, 36, uintptr(unsafe.Pointer(&white)), 4)
}

func msgBox(text string) {
	t, _ := windows.UTF16PtrFromString(text)
	c, _ := windows.UTF16PtrFromString("ColorSpeck")
	windows.MessageBox(0, t, c, windows.MB_OK|windows.MB_ICONINFORMATION)
}
