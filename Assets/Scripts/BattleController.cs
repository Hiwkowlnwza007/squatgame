using System.Collections;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

public class BattleController : MonoBehaviour
{
    [SerializeField] private TMP_Text playerHPText;
    [SerializeField] private TMP_Text enemyHPText;
    [SerializeField] private TMP_Text battleStatusText;
    [SerializeField] private GameObject resultPanel;
    [SerializeField] private TMP_Text resultTitleText;
    [SerializeField] private Button mockPassButton;
    [SerializeField] private Button mockFailButton;
    [SerializeField] private Image playerImage;
    [SerializeField] private Image enemyImage;
    [SerializeField] private Sprite kaijuAttackSprite;

    private const int MaxHP = 100;
    private const int RepsPerSet = 10;
    private const int DefaultCorrectRepsToWin = 6;
    private const float FinalFeedbackSeconds = 2.5f;
    // Each side's total damage stays below MaxHP before the finishing strike.
    private static readonly int[] RobotDamage = { 14, 21, 16, 22 };
    private static readonly int[] KaijuDamage = { 12, 17, 13, 19, 15 };
    private int playerHP;
    private int enemyHP;
    private int completedReps;
    private int correctReps;
    internal static int NextCorrectRepsToWin { get; set; } = DefaultCorrectRepsToWin;
    private int correctRepsToWin;
    private bool waitingForPlayer;
    private bool cameraReady;
    private bool cameraPlayStarted;
    private Coroutine countdown;
    private string trackingMessage;
    private SquatClipReview clipReview;
    private SquatCameraPreview cameraPreview;
    private SquatBattleAvatar battleAvatar;
    private SquatHandPointer handPointer;
    private TMP_Text squatFeedbackText;
    private Sprite kaijuIdleSprite;

    private void Start()
    {
        kaijuIdleSprite = enemyImage.sprite;
        correctRepsToWin = NextCorrectRepsToWin;
        NextCorrectRepsToWin = DefaultCorrectRepsToWin;
        clipReview = gameObject.AddComponent<SquatClipReview>();
        clipReview.Initialize(resultPanel.transform, resultTitleText.font, battleStatusText.font);
        battleStatusText.enableAutoSizing = true;
        battleStatusText.fontSizeMin = 20;
        battleStatusText.fontSizeMax = 34;
        battleStatusText.overflowMode = TextOverflowModes.Overflow;
        cameraPreview = SquatCameraPreview.CreateFrameSource(transform);
        squatFeedbackText = CreateSquatFeedback();
        battleAvatar = gameObject.AddComponent<SquatBattleAvatar>();
        battleAvatar.Initialize(cameraPreview, playerImage);
        SquatCameraControl.AddTo(resultPanel.transform.parent, battleStatusText.font);
        handPointer = SquatHandPointer.Create(resultPanel.GetComponentInParent<Canvas>(true),
            resultTitleText.font, resultPanel.transform);
        gameObject.AddComponent<SquatUdpReceiver>();
        PlayAgain();
    }

    public void MockPass()
    {
        SubmitSquat(true);
    }

    public void MockFail()
    {
        SubmitSquat(false);
    }

    public void SubmitSquat(bool passed, int repId = 0, string pendingClip = null,
        SquatPracticeReceiver.Annotation[] annotations = null)
    {
        if (waitingForPlayer && countdown == null)
        {
            if (!passed && !string.IsNullOrEmpty(pendingClip))
                clipReview.AddPending(repId, pendingClip);

            string feedback = passed ? "ท่าถูกต้อง" : "ปรับท่าครั้งถัดไป\n" +
                SquatPracticeReceiver.Annotation.GetCorrection(annotations,
                    "ลองควบคุมจังหวะย่อและกลับมายืนให้ครบก่อนเริ่มครั้งถัดไป");
            ShowSquatFeedback(feedback, passed
                ? new Color32(190, 255, 213, 255)
                : new Color32(255, 220, 173, 255));
            StartCoroutine(ResolveSquat(passed));
        }
    }

    public void ShowRejectedSquat(string message)
    {
        string reason = string.IsNullOrWhiteSpace(message) ? "ลองสควอทอีกครั้ง" : message;
        ShowSquatFeedback($"ยังไม่นับครั้งนี้\n{reason}", Color.white);
    }

    private TMP_Text CreateSquatFeedback()
    {
        var panel = new GameObject("Squat Feedback", typeof(RectTransform), typeof(Image));
        panel.transform.SetParent(resultPanel.transform.parent, false);
        panel.transform.SetSiblingIndex(resultPanel.transform.GetSiblingIndex());
        var rect = (RectTransform)panel.transform;
        rect.anchorMin = rect.anchorMax = new Vector2(0.5f, 0.5f);
        rect.anchoredPosition = new Vector2(0, -255);
        rect.sizeDelta = new Vector2(680, 76);
        Image background = panel.GetComponent<Image>();
        background.color = new Color32(14, 22, 34, 245);
        background.raycastTarget = false;

        var label = new GameObject("Message", typeof(RectTransform), typeof(TextMeshProUGUI));
        label.transform.SetParent(panel.transform, false);
        var text = label.GetComponent<TextMeshProUGUI>();
        text.rectTransform.anchorMin = Vector2.zero;
        text.rectTransform.anchorMax = Vector2.one;
        bool hasCoach = SquatCoachVisual.AddPortrait(rect);
        text.rectTransform.offsetMin = new Vector2(hasCoach ? 82 : 16, 4);
        text.rectTransform.offsetMax = new Vector2(-16, -4);
        text.font = battleStatusText.font;
        text.alignment = TextAlignmentOptions.Center;
        text.enableAutoSizing = true;
        text.fontSizeMin = 16;
        text.fontSizeMax = 23;
        text.overflowMode = TextOverflowModes.Ellipsis;
        text.richText = false;
        text.raycastTarget = false;
        panel.SetActive(false);
        return text;
    }

    private void ShowSquatFeedback(string message, Color color)
    {
        squatFeedbackText.text = message;
        squatFeedbackText.color = color;
        squatFeedbackText.transform.parent.gameObject.SetActive(true);
    }

    public void OnSquatClipReady(int repId, string path, bool failed)
    {
        clipReview.MarkReady(repId, path, failed);
    }

    public void ShowTrackingStatus(string message)
    {
        trackingMessage = message;
        if (waitingForPlayer && countdown == null)
            RefreshTurnPrompt();
    }

    public void SetCameraReady(bool ready, string message)
    {
        cameraReady = ready;
        if (!ready && countdown != null)
        {
            StopCoroutine(countdown);
            countdown = null;
            SetPlayerInput(waitingForPlayer);
        }

        if (ready && !cameraPlayStarted && countdown == null && waitingForPlayer && !IsSetComplete)
        {
            countdown = StartCoroutine(CountDown());
            SetPlayerInput(waitingForPlayer);
        }

        ShowTrackingStatus(message);
    }

    private IEnumerator CountDown()
    {
        for (int seconds = 3; seconds > 0; seconds--)
        {
            battleStatusText.text = $"เริ่มใน {seconds}\nทำถูกอย่างน้อย {correctRepsToWin} จาก {RepsPerSet} ครั้ง";
            yield return new WaitForSecondsRealtime(1f);
        }

        cameraPlayStarted = true;
        countdown = null;
        SetPlayerInput(waitingForPlayer);
        RefreshTurnPrompt();
    }

    private void RefreshTurnPrompt()
    {
        if (!cameraReady && !string.IsNullOrWhiteSpace(trackingMessage))
            battleStatusText.text = trackingMessage;
        else if (!string.IsNullOrWhiteSpace(trackingMessage))
            battleStatusText.text = GetTurnPrompt() + "\n" + trackingMessage;
        else
            battleStatusText.text = GetTurnPrompt();
    }

    private IEnumerator ResolveSquat(bool passed)
    {
        SetPlayerInput(false);
        completedReps++;
        if (passed)
            correctReps++;

        if (completedReps == RepsPerSet)
        {
            float feedbackUntil = Time.unscaledTime + FinalFeedbackSeconds;
            bool won = correctReps >= correctRepsToWin;
            battleStatusText.text = won ? "Player finishing strike!" : "Kaiju finishing strike!";
            Image attacker = won ? playerImage : enemyImage;
            Image target = won ? enemyImage : playerImage;
            Vector2 home = attacker.rectTransform.anchoredPosition;
            Vector2 advance = (won ? Vector2.right : Vector2.left) * 90f;
            if (!won)
                SetKaijuAttacking(true);
            yield return MoveTo(attacker.rectTransform, home + advance, 0.18f);
            if (won)
                enemyHP = 0;
            else
                playerHP = 0;
            UpdateHP();
            yield return Flash(target, Color.white, 0.25f);
            yield return MoveTo(attacker.rectTransform, home, 0.18f);
            SetKaijuAttacking(false);
            if (Time.unscaledTime < feedbackUntil)
                yield return new WaitForSecondsRealtime(feedbackUntil - Time.unscaledTime);
            FinishBattle(won ? "Victory" : "Defeat");
            yield break;
        }

        int turnIndex = (completedReps - 1) / 2;
        if (completedReps % 2 == 0)
        {
            if (passed)
            {
                RectTransform attacker = playerImage.rectTransform;
                Vector2 home = attacker.anchoredPosition;
                battleStatusText.text = "Player attacks!";
                yield return MoveTo(attacker, home + Vector2.right * 90f, 0.18f);

                enemyHP -= RobotDamage[turnIndex];
                UpdateHP();
                battleStatusText.text = $"Hit! · -{RobotDamage[turnIndex]} HP";
                yield return Flash(enemyImage, Color.white, 0.25f);
                yield return MoveTo(attacker, home, 0.18f);

            }
            else
            {
                battleStatusText.text = "Attack missed.";
                yield return new WaitForSecondsRealtime(0.45f);
            }
        }
        else
        {
            RectTransform attacker = enemyImage.rectTransform;
            Vector2 home = attacker.anchoredPosition;
            battleStatusText.text = "Kaiju attacks!";
            SetKaijuAttacking(true);
            yield return MoveTo(attacker, home + Vector2.left * 90f, 0.18f);

            if (passed)
            {
                battleStatusText.text = "Blocked!";
                yield return Flash(playerImage, Color.cyan, 0.35f);
            }
            else
            {
                playerHP -= KaijuDamage[turnIndex];
                UpdateHP();
                battleStatusText.text = $"Guard broken · -{KaijuDamage[turnIndex]} HP";
                yield return Flash(playerImage, Color.white, 0.25f);
            }

            yield return MoveTo(attacker, home, 0.18f);
            SetKaijuAttacking(false);

        }

        SetPlayerInput(true);
        RefreshTurnPrompt();
    }

    private void SetKaijuAttacking(bool attacking)
    {
        enemyImage.sprite = attacking && kaijuAttackSprite != null ? kaijuAttackSprite : kaijuIdleSprite;
    }

    private IEnumerator Flash(Image target, Color flashColor, float duration)
    {
        Graphic graphic = target == playerImage ? battleAvatar.VisibleGraphic : target;
        Color originalColor = graphic.color;
        bool guarding = target == playerImage && flashColor == Color.cyan;
        if (guarding)
            battleAvatar.SetGuard(true);
        bool useDamageTint = flashColor == Color.white && (target == enemyImage || graphic != target);
        graphic.color = useDamageTint ? new Color(1f, 0.54f, 0.54f) : flashColor;
        yield return new WaitForSecondsRealtime(duration);
        graphic.color = originalColor;
        if (guarding)
            battleAvatar.SetGuard(false);
    }

    private IEnumerator MoveTo(RectTransform target, Vector2 destination, float duration)
    {
        Vector2 start = target.anchoredPosition;
        float elapsed = 0f;

        while (elapsed < duration)
        {
            elapsed += Time.unscaledDeltaTime;
            float progress = Mathf.Clamp01(elapsed / duration);
            target.anchoredPosition = Vector2.Lerp(start, destination, progress);
            yield return null;
        }

        target.anchoredPosition = destination;
    }


    public void PlayAgain()
    {
        if (countdown != null)
            StopCoroutine(countdown);
        countdown = null;
        cameraReady = false;
        cameraPlayStarted = false;
        clipReview.ResetSet();
        playerHP = MaxHP;
        enemyHP = MaxHP;
        completedReps = 0;
        correctReps = 0;
        SetKaijuAttacking(false);

        squatFeedbackText.transform.parent.gameObject.SetActive(false);
        resultPanel.SetActive(false);
        handPointer.SetMenuOpen(false);
        cameraPreview.gameObject.SetActive(true);
        UpdateHP();
        SetPlayerInput(true);
        RecalibratePlayer();
    }

    private void RecalibratePlayer()
    {
        if (TryGetComponent(out SquatUdpReceiver receiver))
            receiver.BeginCalibration();
    }

    public void BackToLobby()
    {
        SceneManager.LoadScene("Lobby");
    }

    private void FinishBattle(string title)
    {
        SetPlayerInput(false);
        battleStatusText.text = $"Set complete · {completedReps}/{RepsPerSet}";
        resultTitleText.text = $"{title}\nCorrect {correctReps} · Incorrect {completedReps - correctReps}";
        squatFeedbackText.transform.parent.gameObject.SetActive(false);
        cameraPreview.gameObject.SetActive(false);
        battleAvatar.PausePreview();
        resultPanel.SetActive(true);
        clipReview.ShowSummary();
        handPointer.SetMenuOpen(true);
        if (!SquatCameraControl.ExternalMenuActive)
            handPointer.PauseForMenu();
    }

    public void ReceiveHandPointer(bool active, float x, float y)
    {
        handPointer.Receive(active, x, y);
    }

    public void ReceiveHandSignal(string type, string state, string gesture)
    {
        handPointer.ReceiveDetectorSignal(type, state, gesture);
    }

    public void MaintainResultMenu()
    {
        if (resultPanel.activeSelf && !handPointer.HasRecentPackets)
            handPointer.PauseForMenu();
    }

    private string GetTurnPrompt()
    {
        if (completedReps == RepsPerSet - 1)
            return "Finishing move · Squat when ready";

        return completedReps % 2 == 0 ? "Kaiju incoming · Squat to defend" : "Your move · Squat to attack";
    }

    public bool IsWaitingForCameraSquat => waitingForPlayer && cameraReady && cameraPlayStarted;
    public bool IsSetComplete => completedReps == RepsPerSet;

    private void UpdateHP()
    {
        playerHPText.text = $"{playerHP}/{MaxHP}";
        enemyHPText.text = $"{enemyHP}/{MaxHP}";
    }

    private void SetPlayerInput(bool enabled)
    {
        waitingForPlayer = enabled;
        mockPassButton.interactable = enabled && countdown == null;
        mockFailButton.interactable = enabled && countdown == null;
    }
}
