#if UNITY_EDITOR
using UnityEditor;
using UnityEngine;

/// <summary>
/// Adds an "Analysis" pane under Edit > Preferences with a toggle to enable the
/// frame-capture marker (FrameMarker.cs) plus its size/position. Settings are
/// stored in EditorPrefs and read by FrameMarker at runtime.
///
/// Keep this file inside an "Editor" folder (as here) so it is compiled only
/// for the editor.
/// </summary>
static class AnalysisPreferences
{
    [SettingsProvider]
    public static SettingsProvider CreateAnalysisPreferences()
    {
        var provider = new SettingsProvider("Preferences/Analysis", SettingsScope.User)
        {
            label = "Analysis",
            guiHandler = (searchContext) =>
            {
                EditorGUI.indentLevel++;
                EditorGUILayout.LabelField("Frame Capture marker", EditorStyles.boldLabel);

                EditorGUI.BeginChangeCheck();

                bool enabled = EditorPrefs.GetBool(FrameMarker.PrefEnabled, true);
                int square = EditorPrefs.GetInt(FrameMarker.PrefSquare, 24);
                int originX = EditorPrefs.GetInt(FrameMarker.PrefOriginX, 0);
                int originY = EditorPrefs.GetInt(FrameMarker.PrefOriginY, 0);

                enabled = EditorGUILayout.Toggle(
                    new GUIContent("Enable frame marker",
                        "Draw the on-screen game-frame counter used by the frame-capture tool. " +
                        "The marker spawns automatically in Play mode and persists across scenes."),
                    enabled);

                using (new EditorGUI.DisabledScope(!enabled))
                {
                    square = EditorGUILayout.IntField(
                        new GUIContent("Square size (px)", "Bigger = more robust to Game-view scaling."),
                        square);
                    originX = EditorGUILayout.IntField(
                        new GUIContent("Origin X", "Marker left edge, in Game-view pixels."), originX);
                    originY = EditorGUILayout.IntField(
                        new GUIContent("Origin Y", "Marker top edge, in Game-view pixels."), originY);
                }

                if (EditorGUI.EndChangeCheck())
                {
                    EditorPrefs.SetBool(FrameMarker.PrefEnabled, enabled);
                    EditorPrefs.SetInt(FrameMarker.PrefSquare, Mathf.Max(4, square));
                    EditorPrefs.SetInt(FrameMarker.PrefOriginX, Mathf.Max(0, originX));
                    EditorPrefs.SetInt(FrameMarker.PrefOriginY, Mathf.Max(0, originY));

                    // Apply live while playing so toggling is immediate.
                    if (Application.isPlaying)
                        FrameMarker.ApplyConfig();
                }

                EditorGUILayout.Space();
                EditorGUILayout.HelpBox(
                    "The marker is drawn in the top-left of the Game view. Run the Game view at " +
                    "1:1 scale or Maximize On Play for cleanest decoding.",
                    MessageType.Info);

                EditorGUI.indentLevel--;
            },
            keywords = new[] { "frame", "capture", "marker", "analysis", "game frame", "counter" }
        };
        return provider;
    }
}
#endif
