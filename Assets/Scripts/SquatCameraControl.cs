using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

public sealed class SquatCameraControl : MonoBehaviour
{
    private const string CameraSetting = "Squat.UseUsbCamera";
    private const string Open = "เปิดกล้อง";
    private const string Close = "ปิดกล้อง";
    private static SquatCameraControl instance;
    internal static bool ExternalMenuActive => instance != null && instance.externalMenu;

    private Process detector;
    private bool externalMenu;
    private TMP_Text powerLabel;
    private TMP_Text cameraLabel;
    private TMP_Text statusLabel;
    private Button cameraButton;
    private Button powerButton;
    private volatile bool ownsPreview;
    private volatile string lastError;
    private float stopDeadline;
    private bool useUsb;
    private string status = "";

    public static void AddTo(Transform canvas, TMP_FontAsset font, bool left = false)
    {
#if UNITY_EDITOR_WIN || UNITY_STANDALONE_WIN
        if (instance == null)
        {
            instance = new GameObject("Squat camera process").AddComponent<SquatCameraControl>();
            DontDestroyOnLoad(instance.gameObject);
            instance.useUsb = PlayerPrefs.GetInt(CameraSetting) == 1;
        }
        var controls = (RectTransform)new GameObject("Camera Controls", typeof(RectTransform)).transform;
        controls.SetParent(canvas, false);
        Vector2 anchor = left ? Vector2.up : Vector2.one;
        controls.anchorMin = controls.anchorMax = controls.pivot = anchor;
        controls.anchoredPosition = Vector2.zero;
        controls.sizeDelta = new Vector2(264, 90);
        instance.CreateControls(controls, font);
#endif
    }

    private void CreateControls(Transform canvas, TMP_FontAsset font)
    {
        cameraButton = CreateButton(canvas, font, -112, 150, ToggleCamera, out cameraLabel);
        powerButton = CreateButton(canvas, font, -12, 92, TogglePower, out powerLabel);
        statusLabel = CreateLabel(canvas, font);
        Place(statusLabel.rectTransform, new Vector2(-12, -50), new Vector2(252, 36));
        statusLabel.alignment = TextAlignmentOptions.TopRight;
        RefreshControls();
    }

    private static Button CreateButton(Transform canvas, TMP_FontAsset font, float x,
        float width, UnityEngine.Events.UnityAction click, out TMP_Text label)
    {
        var item = new GameObject("Camera Button", typeof(RectTransform), typeof(Image), typeof(Button));
        item.transform.SetParent(canvas, false);
        var rect = (RectTransform)item.transform;
        Place(rect, new Vector2(x, -12), new Vector2(width, 34));
        Image background = item.GetComponent<Image>();
        background.color = new Color32(35, 58, 84, 255);
        Button button = item.GetComponent<Button>();
        button.targetGraphic = background;
        button.onClick.AddListener(click);
        label = CreateLabel(rect, font);
        label.rectTransform.anchorMin = Vector2.zero;
        label.rectTransform.anchorMax = Vector2.one;
        label.rectTransform.offsetMin = label.rectTransform.offsetMax = Vector2.zero;
        return button;
    }

    private static TMP_Text CreateLabel(Transform parent, TMP_FontAsset font)
    {
        var item = new GameObject("Camera Label", typeof(RectTransform), typeof(TextMeshProUGUI));
        item.transform.SetParent(parent, false);
        var label = item.GetComponent<TextMeshProUGUI>();
        label.font = font;
        label.fontSize = 16;
        label.alignment = TextAlignmentOptions.Center;
        label.raycastTarget = false;
        return label;
    }

    private static void Place(RectTransform rect, Vector2 position, Vector2 size)
    {
        rect.anchorMin = rect.anchorMax = rect.pivot = Vector2.one;
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
    }

    private void ToggleCamera()
    {
        useUsb = !useUsb;
        PlayerPrefs.SetInt(CameraSetting, useUsb ? 1 : 0);
        RefreshControls();
    }

    private void TogglePower()
    {
        if (detector == null)
            StartDetector();
        else
            StopDetector();
        RefreshControls();
    }

    private void StartDetector()
    {
        string root = Path.GetDirectoryName(Application.dataPath);
        string script = Path.Combine(root, "Tools", "run_live_camera.py");
        if (!File.Exists(script))
        {
            status = "หาไฟล์ตัวเปิดกล้องไม่พบ";
            return;
        }

        // The preview port also prevents starting a second copy from the separate launcher.
        try
        {
            using var probe = new TcpClient();
            probe.Connect(IPAddress.Loopback, 8766);
            status = "มีกล้องเปิดจากโปรแกรมอื่นอยู่";
            return;
        }
        catch (SocketException error) when (error.SocketErrorCode == SocketError.ConnectionRefused)
        {
        }
        catch (SocketException error)
        {
            status = "ตรวจสถานะกล้องไม่สำเร็จ";
            UnityEngine.Debug.LogWarning(error.Message);
            return;
        }

        string python = Path.Combine(root, ".venv", "Scripts", "python.exe");
        string legacyPython = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            "Downloads", "SquatDetection_Prototype", ".venv", "Scripts", "python.exe");
        if (!File.Exists(python))
            python = File.Exists(legacyPython) ? legacyPython : "python.exe";

        string cameraName = useUsb ? "Cam Mini" : "HP Wide Vision HD Camera";
        string currentDetector = Path.Combine(root, "Tools", "MediaPipeCurrent");
        externalMenu = File.Exists(Path.Combine(currentDetector, "squat_detector.py"));
        string detectorPath = externalMenu ? currentDetector : Path.Combine(root, "Tools", "MediaPipe");
        // Keep the existing preview launcher and append Unity's detector options in memory.
        const string bootstrap =
            "import runpy,sys,pathlib; script,detector,rotation,menu=sys.argv[1:5]; " +
            "tools=pathlib.Path(script).parent; " +
            "sys.path[:0]=[str(tools/'PythonPackages'),detector,str(tools)]; " +
            "import squat_detector; run_detector=squat_detector.main; " +
            "options=['--clip-style','video']+(['--external-menu','--rotate',rotation] if menu=='1' else []); " +
            "squat_detector.main=lambda args,**kwargs:run_detector(args+options,**kwargs); " +
            "sys.argv=[script,detector]+sys.argv[5:]; runpy.run_path(script,run_name='__main__')";
        string menuMode = externalMenu ? "1" : "0";
        string arguments = $"-c \"{bootstrap}\" \"{script}\" \"{detectorPath}\" " +
            $"{SquatCameraOrientation.QuarterTurns * 90} {menuMode} --camera-name \"{cameraName}\"";
        var start = new ProcessStartInfo(python, $"-X utf8 -u {arguments}")
        {
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true
        };
        ownsPreview = false;
        lastError = null;
        var process = new Process { StartInfo = start };
        process.OutputDataReceived += (sender, line) =>
        {
            if (ReferenceEquals(sender, detector) && line.Data == "Unity camera preview: port 8766")
                ownsPreview = true;
        };
        process.ErrorDataReceived += (sender, line) =>
        {
            if (ReferenceEquals(sender, detector) && !string.IsNullOrWhiteSpace(line.Data))
                lastError = line.Data;
        };
        try
        {
            process.Start();
            detector = process;
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            status = "กำลังเปิดกล้อง…";
        }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
        {
            if (detector == null)
            {
                externalMenu = false;
                process.Dispose();
            }
            else
                StopDetector();
            status = "เปิดกล้องไม่สำเร็จ";
            UnityEngine.Debug.LogWarning(error.Message);
        }
    }

    private void Update()
    {
        if (detector == null)
            return;

        if (detector.HasExited)
        {
            detector.Dispose();
            detector = null;
            externalMenu = false;
            status = stopDeadline > 0 ? "" : "กล้องหยุดทำงาน · ลองเปิดใหม่";
            if (stopDeadline == 0 && lastError != null)
                UnityEngine.Debug.LogWarning(lastError);
            stopDeadline = 0;
            NotifyCameraStopped();
            RefreshControls();
        }
        else if (stopDeadline > 0 && Time.unscaledTime >= stopDeadline)
        {
            KillDetector();
        }
        else if (stopDeadline == 0 && ownsPreview && status.Length != 0)
        {
            status = "";
            RefreshControls();
        }
    }

    private void StopDetector()
    {
        stopDeadline = Time.unscaledTime + 3f;
        status = "กำลังปิดกล้อง…";
        NotifyCameraStopped();
        if (ownsPreview)
            SquatPracticeReceiver.SendCommand("{\"cmd\":\"quit\"}");
        else
            KillDetector();
    }

    private static void NotifyCameraStopped()
    {
        var battle = FindAnyObjectByType<BattleController>();
        if (battle != null)
            battle.SetCameraReady(false, "กล้องปิดอยู่ · กดเปิดกล้องเพื่อเล่นต่อ");
        var practice = FindAnyObjectByType<SquatPracticeUI>();
        if (practice != null)
            practice.DetectorChanged();
    }

    private void KillDetector()
    {
        try
        {
            if (!detector.HasExited)
                detector.Kill();
        }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
        {
            UnityEngine.Debug.LogWarning(error.Message);
        }
    }

    private void RefreshControls()
    {
        if (powerButton == null)
            return;

        cameraButton.interactable = detector == null;
        cameraLabel.text = useUsb ? "กล้อง USB" : "กล้องโน้ตบุ๊ก";
        powerButton.interactable = stopDeadline == 0;
        powerLabel.text = detector == null ? Open : Close;
        statusLabel.text = status;
    }

    private void OnApplicationQuit()
    {
        if (detector == null)
            return;

        if (ownsPreview)
            SquatPracticeReceiver.SendCommand("{\"cmd\":\"quit\"}");
        if (!ownsPreview || !detector.WaitForExit(1500))
            KillDetector();
        detector.Dispose();
        detector = null;
    }

    private void OnDestroy()
    {
        OnApplicationQuit();
        if (instance == this)
            instance = null;
    }
}
