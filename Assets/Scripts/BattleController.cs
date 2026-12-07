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

    private const int MaxHP = 100;
    private const int RepsPerSet = 10;
    private const int CorrectRepsToWin = 6;
    // Each side's total damage stays below MaxHP before the finishing strike.
    private static readonly int[] RobotDamage = { 14, 21, 16, 22 };
    private static readonly int[] KaijuDamage = { 12, 17, 13, 19, 15 };
    private int playerHP;
    private int enemyHP;
    private int completedReps;
    private int correctReps;
    private bool waitingForPlayer;
    private bool cameraReady;
    private string trackingMessage;
    private SquatClipReview clipReview;
    private SquatCameraPreview cameraPreview;
    private SquatBattleAvatar battleAvatar;
    private SquatHandPointer handPointer;

    private void Start()
    {
        clipReview = gameObject.AddComponent<SquatClipReview>();
        clipReview.Initialize(resultPanel.transform, resultTitleText);
        cameraPreview = SquatCameraPreview.Create(resultPanel.transform, resultTitleText.font);
        battleAvatar = gameObject.AddComponent<SquatBattleAvatar>();
        battleAvatar.Initialize(cameraPreview, playerImage);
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

    public void SubmitSquat(bool passed, int repId = 0, string pendingClip = null)
    {
        if (waitingForPlayer)
        {
            if (!passed && !string.IsNullOrEmpty(pendingClip))
                clipReview.AddPending(repId, pendingClip);

            StartCoroutine(ResolveSquat(passed));
        }
    }

    public void OnSquatClipReady(int repId, string path)
    {
        clipReview.MarkReady(repId, path);
    }

    public void ShowTrackingStatus(string message)
    {
        trackingMessage = message;
        if (waitingForPlayer)
            RefreshTurnPrompt();
    }

    public void SetCameraReady(bool ready, string message)
    {
        cameraReady = ready;
        ShowTrackingStatus(message);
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
            bool won = correctReps >= CorrectRepsToWin;
            battleStatusText.text = won ? "Robot finishing strike!" : "Kaiju finishing strike!";
            Image attacker = won ? playerImage : enemyImage;
            Image target = won ? enemyImage : playerImage;
            Vector2 home = attacker.rectTransform.anchoredPosition;
            Vector2 advance = (won ? Vector2.right : Vector2.left) * 90f;
            yield return MoveTo(attacker.rectTransform, home + advance, 0.18f);
            if (won)
                enemyHP = 0;
            else
                playerHP = 0;
            UpdateHP();
            yield return Flash(target, Color.white, 0.25f);
            yield return MoveTo(attacker.rectTransform, home, 0.18f);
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
                battleStatusText.text = "Robot attacks!";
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

        }

        SetPlayerInput(true);
        RefreshTurnPrompt();
    }

    private IEnumerator Flash(Image target, Color flashColor, float duration)
    {
        Graphic graphic = target == playerImage ? battleAvatar.VisibleGraphic : target;
        Color originalColor = graphic.color;
        bool guarding = target == playerImage && flashColor == Color.cyan;
        if (guarding)
            battleAvatar.SetGuard(true);
        graphic.color = graphic == target || flashColor != Color.white
            ? flashColor : new Color(1f, 0.54f, 0.54f);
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
        clipReview.ResetSet();
        playerHP = MaxHP;
        enemyHP = MaxHP;
        completedReps = 0;
        correctReps = 0;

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
        cameraPreview.gameObject.SetActive(false);
        battleAvatar.PausePreview();
        resultPanel.SetActive(true);
        clipReview.ShowSummary();
        handPointer.SetMenuOpen(true);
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

    public bool IsWaitingForSquat => waitingForPlayer;
    public bool IsWaitingForCameraSquat => waitingForPlayer && cameraReady;
    public bool IsSetComplete => completedReps == RepsPerSet;

    private void UpdateHP()
    {
        playerHPText.text = $"{playerHP}/{MaxHP}";
        enemyHPText.text = $"{enemyHP}/{MaxHP}";
    }

    private void SetPlayerInput(bool enabled)
    {
        waitingForPlayer = enabled;
        mockPassButton.interactable = enabled;
        mockFailButton.interactable = enabled;
    }
}
