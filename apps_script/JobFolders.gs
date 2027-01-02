/**
 * Job Folders: receives a tailored CV + cover letter from the job-alert
 * "Drive pack" workflow and saves them in your Google Drive.
 *
 * Creates:  My Drive / Job Applications / <Company> - <Title> (<date>) /
 *             <First Last> Resume.pdf
 *             Cover Letter - <Company>      (Google Doc, editable)
 *             Job Description - <Company>   (Google Doc)
 *
 * Pressing the button again for the same job on the same day replaces the
 * files in that folder (old copies go to the Drive trash).
 *
 * action "draft" (the Email button on LinkedIn post cards): creates a Gmail
 * DRAFT to the address in the post with the tailored CV attached. It never
 * sends anything; you review and send it yourself from Gmail.
 *
 * Setup: see apps_script/README.md. The script runs as you, so files are
 * owned by you. Requests without the right UPLOAD_TOKEN are ignored.
 */

function doPost(e) {
  try {
    var expected = PropertiesService.getScriptProperties().getProperty('UPLOAD_TOKEN');
    var body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    if (!expected || body.token !== expected) {
      return json_({ ok: false, error: 'forbidden (UPLOAD_TOKEN does not match)' });
    }
    if (body.action === 'draft') return createDraft_(body);
    if (!body.folder) return json_({ ok: false, error: 'missing folder name' });

    var root = getOrCreateFolder_(DriveApp.getRootFolder(), safeName_(body.root || 'Job Applications'));
    var folder = getOrCreateFolder_(root, safeName_(body.folder));

    (body.files || []).forEach(function (f) {
      var name = safeName_(f.name);
      trashByName_(folder, name);
      var blob = Utilities.newBlob(Utilities.base64Decode(f.data), f.mimeType || 'application/pdf', name);
      folder.createFile(blob);
    });

    (body.docs || []).forEach(function (d) {
      var name = safeName_(d.name);
      trashByName_(folder, name);
      var doc = DocumentApp.create(name);
      var text = doc.getBody();
      text.setText(d.text || '');
      text.editAsText().setFontFamily('Arial').setFontSize(11);
      doc.saveAndClose();
      DriveApp.getFileById(doc.getId()).moveTo(folder);
    });

    return json_({ ok: true, folderUrl: folder.getUrl(), folderId: folder.getId() });
  } catch (err) {
    return json_({ ok: false, error: String(err && err.message || err) });
  }
}

/** Gmail draft only (never sent) with the attached files. */
function createDraft_(body) {
  var to = String(body.to || '').trim();
  if (!/^[^\s@,;<>]+@[^\s@,;<>]+\.[A-Za-z]{2,}$/.test(to)) {
    return json_({ ok: false, error: 'invalid recipient address' });
  }
  var attachments = (body.files || []).map(function (f) {
    return Utilities.newBlob(Utilities.base64Decode(f.data), f.mimeType || 'application/pdf',
                             safeName_(f.name));
  });
  var draft = GmailApp.createDraft(to, String(body.subject || 'Job application'),
                                   String(body.text || ''), { attachments: attachments });
  return json_({ ok: true, draftId: draft.getId(),
                 draftUrl: 'https://mail.google.com/mail/u/0/#drafts' });
}

/** Open the web app URL in a browser to check the deployment works. */
function doGet() {
  return json_({ ok: true, service: 'job-folders', drafts: true });
}

function getOrCreateFolder_(parent, name) {
  var it = parent.getFoldersByName(name);
  return it.hasNext() ? it.next() : parent.createFolder(name);
}

function trashByName_(folder, name) {
  var it = folder.getFilesByName(name);
  while (it.hasNext()) it.next().setTrashed(true);
}

function safeName_(name) {
  return String(name || 'Untitled').replace(/[\\\/\u0000-\u001f]+/g, ' ').trim().slice(0, 120);
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

/**
 * Run once from the editor (select "authorize" and press Run) so Google asks
 * for Drive + Docs + Gmail permission before the first real upload.
 */
function authorize() {
  DriveApp.getRootFolder();
  GmailApp.getDrafts();
  DocumentApp.create('job-folders permission check').getId();
  var files = DriveApp.getFilesByName('job-folders permission check');
  while (files.hasNext()) files.next().setTrashed(true);
}
