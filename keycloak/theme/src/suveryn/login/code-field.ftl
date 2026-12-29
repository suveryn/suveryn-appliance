<#-- The two-step code's field (suveryn-tracker#424; boards A05, A06 and A09): one ordinary text field, named by
     its label and described by the help text or, after a wrong code, by the error in its place. js/codeBoxes.js
     draws a box per digit over it; without JavaScript it stays the field it is. What Keycloak receives is the
     field's value, under the name its page uses ("otp" at sign-in, "totp" at set-up).
     No error icon in the field: the boxes leave no room for it, so it stands before the sentence.
     The script follows the field directly and isn't deferred, so the boxes are normally there at the first paint;
     on a very slow connection the plain field, which works, may show first. -->
<#macro input name label digits error="" errorId="input-error-${name}" hint="" required=false autofocus=false>
<div class="${properties.kcFormGroupClass}">
    <div class="${properties.kcFormGroupLabelClass}">
        <label for="${name}" class="${properties.kcFormLabelClass}">
            <span class="${properties.kcFormLabelTextClass}">${label}</span>
        </label>
    </div>
    <span class="${properties.kcInputClass} <#if error?has_content>${properties.kcError}</#if>" data-code-digits="${digits?c}">
        <input id="${name}" name="${name}" type="text" inputmode="numeric" autocomplete="one-time-code"
               <#if required>required</#if> <#if autofocus>autofocus</#if>
               <#if error?has_content>aria-invalid="true" aria-describedby="${errorId}"<#elseif hint?has_content>aria-describedby="${name}-hint"</#if>/>
    </span>
    <script src="${url.resourcesPath}/js/codeBoxes.js"></script>
    <#if error?has_content || hint?has_content>
    <div class="${properties.kcFormHelperTextClass}">
        <div class="${properties.kcInputHelperTextClass}">
            <#if error?has_content>
            <div class="${properties.kcInputHelperTextItemClass} ${properties.kcError} suv-code-error" aria-live="polite">
                <i class="${properties.kcInputErrorIconClass}" aria-hidden="true"></i>
                <span id="${errorId}" class="${properties.kcInputErrorMessageClass}">${error}</span>
            </div>
            <#else>
            <div class="${properties.kcInputHelperTextItemClass}">
                <span id="${name}-hint" class="${properties.kcInputHelperTextItemTextClass}">${hint}</span>
            </div>
            </#if>
        </div>
    </div>
    </#if>
</div>
</#macro>
