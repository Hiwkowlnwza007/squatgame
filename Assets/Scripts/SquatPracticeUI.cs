using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;
using UnityEngine.Video;

public class SquatPracticeUI : MonoBehaviour
{
    private const string DemoInstruction = "ดูคลิปแล้วลองทำตาม 1 ครั้ง\nยืนตรง → ย่อตัว → กลับมายืนตรง";

    [SerializeField] private VideoPlayer demoVideo;
    [SerializeField] private TMP_Text statusText;
    [SerializeField] private Button beginPracticeButton;

    private TMP_Text tryButtonText;
    private Button startGameButton;
    private SquatHandPointer handPointer;
    private string detectorState;
    private string guidance;
    private string feedback;
    private float nextCalibrationRequest;
    private bool squatInProgress;
    private bool waitingForCalibration;
    private bool calibrationStarted;
    private bool calibrated;
    private bool ready;
    private bool awaitingResult;
    private bool completedAttempt;

    private void Start()
    {
        tryButtonText = beginPracticeButton.GetComponentInChildren<TMP_Text>();
        statusText.fontSizeMax = 38;
        statusText.rectTransform.anchoredPosition = new Vector2(0, -119);
        statusText.rectTransform.sizeDelta = new Vector2(870, 112);
        SquatCameraPreview.Create(statusText.transform.parent, statusText.font,
            new Vector2(0.5f, 0.5f), new Vector2(218, 241), new Vector2(394, 302))
            .gameObject.SetActive(true);

        startGameButton = Instantiate(beginPracticeButton, beginPracticeButton.transform.parent);
        startGameButton.name = "Start Game";
        startGameButton.onClick = new Button.ButtonClickedEvent();
        startGameButton.onClick.AddListener(StartBattle);
        startGameButton.GetComponentInChildren<TMP_Text>().text = "Start Game";
        ((RectTransform)startGameButton.transform).anchoredPosition = new Vector2(0, -194);
        handPointer = SquatHandPointer.Create(statusText.GetComponentInParent<Canvas>(), statusText.font);

        DetectorChanged();
        RequestCalibration();
    }

    private void Update()
    {
        if (waitingForCalibration && Time.unscaledTime >= nextCalibrationRequest)
            RequestCalibration();

        if (ready && !awaitingResult && !handPointer.HasRecentPackets)
            handPointer.PauseForMenu();
    }

    private void RequestCalibration()
    {
        nextCalibrationRequest = Time.unscaledTime + 5f;
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"all_checks\"}");
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"recalibrate\"}");
    }

    public void DetectorChanged()
    {
        detectorState = null;
        guidance = "เปิด Start-LiveCamera เพื่อเริ่มคาลิเบรต";
        ready = calibrated = calibrationStarted = false;
        waitingForCalibration = true;
        CancelAttempt();
        Refresh();
    }

    public void BeginPractice()
    {
        if (!ready || awaitingResult)
            return;

        awaitingResult = true;
        squatInProgress = false;
        feedback = null;
        guidance = "พร้อมแล้ว ลองสควอท 1 ครั้ง";
        Refresh();
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"resume\"}");
    }

    public void StartSquat()
    {
        if (ready && awaitingResult)
            squatInProgress = true;
    }

    public void ShowResult(bool correct, SquatPracticeReceiver.Annotation[] annotations)
    {
        if (!ready || !squatInProgress)
            return;

        CancelAttempt();
        completedAttempt = true;
        guidance = null;
        feedback = correct ? "ทำได้ดี ครั้งนี้ระบบไม่พบจุดที่ต้องแก้" : GetCorrection(annotations);
        Refresh();
    }

    public void RejectSquat(string message)
    {
        if (!squatInProgress)
            return;

        CancelAttempt();
        guidance = null;
        feedback = string.IsNullOrWhiteSpace(message) ? "ระบบวัดท่าได้ไม่ครบ ลองใหม่อีกครั้ง" : message;
        Refresh();
    }

    private static string GetCorrection(SquatPracticeReceiver.Annotation[] annotations)
    {
        if (annotations != null)
        {
            foreach (SquatPracticeReceiver.Annotation correction in annotations)
            {
                if (correction == null)
                    continue;

                if (!string.IsNullOrWhiteSpace(correction.detail))
                    return correction.detail;

                if (!string.IsNullOrWhiteSpace(correction.what_wrong))
                    return string.IsNullOrWhiteSpace(correction.how_to_fix)
                        ? correction.what_wrong
                        : $"{correction.what_wrong}\n{correction.how_to_fix}";

                if (!string.IsNullOrWhiteSpace(correction.how_to_fix))
                    return correction.how_to_fix;
            }
        }

        return "ลองดูคลิปอีกครั้ง แล้วค่อย ๆ ปรับท่าตามตัวอย่าง";
    }

    public void ShowCalibration(float progress, string message)
    {
        calibrated = false;
        calibrationStarted = true;
        waitingForCalibration = false;
        int percent = Mathf.RoundToInt(Mathf.Clamp01(progress) * 100);
        ShowTrackingUnavailable($"คาลิเบรต {percent}% · {message}");
    }

    public void CalibrationComplete()
    {
        calibrated = true;
        waitingForCalibration = false;
        ready = true;
        guidance = null;
        Refresh();
    }

    public void ShowDetectorState(string state)
    {
        detectorState = state;
        switch (state)
        {
            case "PREP":
                calibrated = calibrationStarted = false;
                waitingForCalibration = false;
                ShowTrackingUnavailable("ยืนให้กล้องเห็นทั้งตัวและหันเฉียง 30–45°");
                break;
            case "CALIBRATE":
                ShowCalibration(0f, "ยืนตรงและอยู่นิ่ง ๆ");
                break;
            case "PAUSED":
                if (awaitingResult)
                {
                    CancelAttempt();
                    guidance = "กดปุ่มลองสควอทเพื่อฝึกต่อ";
                }
                ready = calibrated;
                Refresh();
                break;
            case "LOST":
                ShowTrackingUnavailable("ถอยจนเห็นทั้งตัวในกล้อง");
                break;
            case "PLAY":
                if (calibrated || calibrationStarted)
                    CalibrationComplete();
                break;
        }
    }

    public void ShowTrackingUnavailable(string message)
    {
        ready = false;
        guidance = message;
        CancelAttempt();
        Refresh();
    }

    private void CancelAttempt()
    {
        awaitingResult = false;
        squatInProgress = false;
    }

    public void ReceiveHandPointer(bool active, float x, float y)
    {
        handPointer?.Receive(active, x, y);
    }

    public void ReceiveHandSignal(string type, string state, string gesture)
    {
        handPointer?.ReceiveDetectorSignal(type, state, gesture);
    }

    public void ReplayVideo()
    {
        demoVideo.Stop();
        demoVideo.Play();
    }

    public void BackToLobby()
    {
        SceneManager.LoadScene("Lobby");
    }

    private void StartBattle()
    {
        if (completedAttempt)
            SceneManager.LoadScene("Battle");
    }

    private void Refresh()
    {
        if (tryButtonText == null)
            return;

        statusText.text = feedback != null ? feedback : DemoInstruction;
        if (!string.IsNullOrWhiteSpace(guidance))
            statusText.text += "\n" + guidance;

        beginPracticeButton.interactable = ready && !awaitingResult;
        tryButtonText.text = awaitingResult ? "Waiting..." :
            feedback != null ? "Try Again" : "Try a Squat";
        startGameButton.gameObject.SetActive(completedAttempt);
        handPointer.SetMenuOpen(!awaitingResult);
    }
}
