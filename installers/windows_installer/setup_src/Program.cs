using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Principal;
using System.Text;

namespace ZhiYinSetup
{
    class Program
    {
        private const string RepoZipUrl = "https://github.com/Xavier05273/ZhiYin/archive/refs/heads/main.zip";

        static int Main(string[] args)
        {
            Console.OutputEncoding = Encoding.UTF8;
            Console.Title = "ZhiYin 安裝程式";

            bool useWsl = false;
            bool noPause = false;
            string wslDistro = "";

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "-h" || a == "--help" || a == "/?")
                {
                    PrintHelp();
                    return 0;
                }
                else if (a == "--wsl" || a == "-UseWsl")
                {
                    useWsl = true;
                }
                else if (a == "--no-pause" || a == "-NoPause")
                {
                    noPause = true;
                }
                else if ((a == "--distro" || a == "-WslDistro") && i + 1 < args.Length)
                {
                    wslDistro = args[++i];
                }
            }

            if (!IsAdministrator())
            {
                Console.WriteLine("正在請求系統管理員權限 (Requesting Administrator privileges)...");
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = Process.GetCurrentProcess().MainModule.FileName,
                        Arguments = string.Join(" ", QuoteArgs(args)),
                        Verb = "runas",
                        UseShellExecute = true
                    };
                    var proc = Process.Start(psi);
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("無法取得系統管理員權限: " + ex.Message);
                    PauseIfNeeded(noPause);
                    return 1;
                }
            }

            Console.WriteLine("==================================================");
            Console.WriteLine("  ZhiYin");
            Console.WriteLine("  Windows 一鍵安裝程式");
            Console.WriteLine("==================================================");
            Console.WriteLine();

            try
            {
                string installPs1 = FindLocalInstallScript();
                if (installPs1 == null)
                {
                    Console.WriteLine("未偵測到本地專案目錄，將自動從 GitHub 下載最新版本...");
                    string targetDir = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "ZhiYin"
                    );
                    DownloadAndExtractRepo(targetDir);
                    installPs1 = Path.Combine(targetDir, "installers", "windows_installer", "install.ps1");
                    if (!File.Exists(installPs1))
                    {
                        installPs1 = Path.Combine(targetDir, "windows_installer", "install.ps1");
                    }
                    if (!File.Exists(installPs1))
                    {
                        throw new FileNotFoundException("下載後找不到安裝腳本: " + installPs1);
                    }
                }
                else
                {
                    Console.WriteLine("使用本地專案安裝腳本: " + installPs1);
                }

                var psArgs = new StringBuilder();
                psArgs.Append("-NoProfile -ExecutionPolicy Bypass -File \"");
                psArgs.Append(installPs1);
                psArgs.Append("\"");
                if (useWsl) psArgs.Append(" -UseWsl");
                if (!string.IsNullOrEmpty(wslDistro)) psArgs.Append(" -WslDistro \"" + wslDistro + "\"");
                if (noPause) psArgs.Append(" -NoPause");

                var psi = new ProcessStartInfo
                {
                    FileName = "powershell.exe",
                    Arguments = psArgs.ToString(),
                    UseShellExecute = false
                };

                var proc = Process.Start(psi);
                proc.WaitForExit();
                return proc.ExitCode;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine();
                Console.Error.WriteLine("[錯誤] 安裝失敗: " + ex.Message);
                PauseIfNeeded(noPause);
                return 1;
            }
        }

        private static string FindLocalInstallScript()
        {
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string parentDir = Directory.GetParent(exeDir) != null ? Directory.GetParent(exeDir).FullName : exeDir;
            string grandParentDir = Directory.GetParent(parentDir) != null ? Directory.GetParent(parentDir).FullName : parentDir;
            string[] candidates = new[]
            {
                Path.Combine(exeDir, "install.ps1"),
                Path.Combine(exeDir, "installers", "windows_installer", "install.ps1"),
                Path.Combine(exeDir, "windows_installer", "install.ps1"),
                Path.Combine(parentDir, "installers", "windows_installer", "install.ps1"),
                Path.Combine(parentDir, "windows_installer", "install.ps1"),
                Path.Combine(grandParentDir, "installers", "windows_installer", "install.ps1")
            };
            foreach (string c in candidates)
            {
                if (File.Exists(c)) return c;
            }
            return null;
        }

        private static void DownloadAndExtractRepo(string targetDir)
        {
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | SecurityProtocolType.Tls11 | SecurityProtocolType.Tls;

            string tempRoot = Path.Combine(Path.GetTempPath(), "ZhiYin_Setup_" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(tempRoot);
            string zipPath = Path.Combine(tempRoot, "zhiyin.zip");
            string extractDir = Path.Combine(tempRoot, "extracted");

            try
            {
                Console.WriteLine("下載中: " + RepoZipUrl);
                using (var wc = new WebClient())
                {
                    wc.Headers.Add("User-Agent", "ZhiYin-Setup/1.0");
                    wc.DownloadFile(RepoZipUrl, zipPath);
                }

                Console.WriteLine("解壓縮至: " + targetDir);
                ZipFile.ExtractToDirectory(zipPath, extractDir);

                string[] topDirs = Directory.GetDirectories(extractDir);
                string sourceDir = topDirs.Length == 1 ? topDirs[0] : extractDir;

                Directory.CreateDirectory(targetDir);
                CopyDirectory(sourceDir, targetDir);
            }
            finally
            {
                try { Directory.Delete(tempRoot, true); } catch { }
            }
        }

        private static void CopyDirectory(string sourceDir, string destDir)
        {
            Directory.CreateDirectory(destDir);
            foreach (string file in Directory.GetFiles(sourceDir))
            {
                string destFile = Path.Combine(destDir, Path.GetFileName(file));
                File.Copy(file, destFile, true);
            }
            foreach (string dir in Directory.GetDirectories(sourceDir))
            {
                string destSub = Path.Combine(destDir, Path.GetFileName(dir));
                CopyDirectory(dir, destSub);
            }
        }

        private static bool IsAdministrator()
        {
            using (var identity = WindowsIdentity.GetCurrent())
            {
                var principal = new WindowsPrincipal(identity);
                return principal.IsInRole(WindowsBuiltInRole.Administrator);
            }
        }

        private static string[] QuoteArgs(string[] args)
        {
            string[] quoted = new string[args.Length];
            for (int i = 0; i < args.Length; i++)
            {
                quoted[i] = args[i].Contains(" ") ? "\"" + args[i] + "\"" : args[i];
            }
            return quoted;
        }

        private static void PauseIfNeeded(bool noPause)
        {
            if (!noPause)
            {
                Console.WriteLine();
                Console.Write("按 Enter 鍵結束...");
                Console.ReadLine();
            }
        }

        private static void PrintHelp()
        {
            Console.WriteLine("ZhiYin Windows 安裝程式");
            Console.WriteLine("用法: setup.exe [選項]");
            Console.WriteLine("  --wsl             強制使用 WSL2 模式執行推論伺服器");
            Console.WriteLine("  --distro <name>   指定 WSL2 發行版名稱 (例如 Ubuntu-24.04)");
            Console.WriteLine("  --no-pause        安裝結束後不暫停等待按鍵");
            Console.WriteLine("  -h, --help        顯示此說明");
        }
    }
}
